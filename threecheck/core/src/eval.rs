//! A three-check-native handcrafted evaluation.
//!
//! The design constraint that makes this different from a standard-chess eval:
//! **a check is not a tactic, it is the win condition.** Delivering a check
//! permanently moves you one step closer to the game ending, so a checking
//! attack has value even when it costs material. A standard-chess eval sees a
//! queen sacrifice that gives check as "down a queen"; three-check has to see
//! it as "one check closer, with the initiative".
//!
//! Three facts drive the terms:
//!
//! 1. **The counters are score.** A player who needs one check while the
//!    opponent needs three is not slightly better, they are winning. The
//!    `check_progress` term prices that explicitly.
//! 2. **Checks come from lines.** Rensch's first rule is to keep the diagonals
//!    to your own king closed, and the second is to watch open files. The
//!    `king_pressure` and `open_lines` terms measure latent slider checks:
//!    a queen aligned with a king through at most one blocker is a check
//!    waiting to happen, and the eval should know it before the search does.
//! 3. **A queen gets her two.** With very few exceptions a queen that gives
//!    check can give a second one, so queen presence is worth more than its
//!    material in a position where checks are the currency.
//!
//! Every term is behind a flag so the method catalog's ablations are a matter
//! of constructing the evaluator differently, not of editing this file.

use shakmaty::variant::ThreeCheck;
use shakmaty::{attacks, Board, Color, KnownOutcome, Outcome, Position, Role, Square};

/// Standard-chess material values, lightly adjusted for three-check.
///
/// A bishop and a queen are worth a little more than in orthodox chess because
/// they are the pieces that open and use the long lines to a king; a knight is
/// worth a little less because it cannot give a check from a distance. The
/// numbers are deliberately round: they are hypotheses to be measured, not a
/// fitted table pretending to three significant figures.
pub const fn piece_value(role: Role) -> i32 {
    match role {
        Role::Pawn => 100,
        Role::Knight => 310,
        Role::Bishop => 345,
        Role::Rook => 500,
        Role::Queen => 980,
        Role::King => 0, // the king is the target, not material
    }
}

/// Which evaluation terms are switched on. The ablation surface of M1.
#[derive(Clone, Copy, Debug)]
pub struct EvalFlags {
    pub material: bool,
    /// How many checks each side still needs. The flagship three-check term.
    pub check_progress: bool,
    /// Latent slider checks against the enemy king (our attacking pressure).
    pub king_pressure: bool,
    /// Latent slider checks against our own king (the defensive half of the
    /// same geometry, separated so the two can be ablated independently).
    pub open_lines: bool,
    /// Pawns near the king: the standard shield, still real here.
    pub pawn_shield: bool,
    pub mobility: bool,
    pub pst: bool,
}

impl Default for EvalFlags {
    fn default() -> Self {
        Self {
            material: true,
            check_progress: true,
            king_pressure: true,
            open_lines: true,
            pawn_shield: true,
            mobility: true,
            pst: true,
        }
    }
}

impl EvalFlags {
    /// All terms off — the starting point for building a flag set by name.
    pub const NONE: EvalFlags = EvalFlags {
        material: false,
        check_progress: false,
        king_pressure: false,
        open_lines: false,
        pawn_shield: false,
        mobility: false,
        pst: false,
    };

    /// Enable a term by name. Returns false for an unknown name so the caller
    /// can report a typo rather than silently running a different experiment.
    pub fn enable(&mut self, term: &str) -> bool {
        match term {
            "material" => self.material = true,
            "check_progress" => self.check_progress = true,
            "king_pressure" => self.king_pressure = true,
            "open_lines" => self.open_lines = true,
            "pawn_shield" => self.pawn_shield = true,
            "mobility" => self.mobility = true,
            "pst" => self.pst = true,
            _ => return false,
        }
        true
    }

    pub fn names(&self) -> Vec<&'static str> {
        let mut out = Vec::new();
        if self.material {
            out.push("material");
        }
        if self.check_progress {
            out.push("check_progress");
        }
        if self.king_pressure {
            out.push("king_pressure");
        }
        if self.open_lines {
            out.push("open_lines");
        }
        if self.pawn_shield {
            out.push("pawn_shield");
        }
        if self.mobility {
            out.push("mobility");
        }
        if self.pst {
            out.push("pst");
        }
        out
    }
}

// Term weights. Round numbers, for the same reason as the piece values: they
// are hypotheses. The ablation series in `PROGRESS.md` is what turns them into
// measurements.
const CHECK_PROGRESS_1: i32 = 520; // value of needing one check (vs three)
const CHECK_PROGRESS_2: i32 = 190; // value of needing two checks (vs three)
const PRESSURE_QUEEN: i32 = 26; // per aligned queen
const PRESSURE_ROOK: i32 = 18;
const PRESSURE_BISHOP: i32 = 17; // diagonals are the fastest checks
const DANGER_QUEEN: i32 = 22;
const DANGER_ROOK: i32 = 16;
const DANGER_BISHOP: i32 = 19;
const SHIELD_BONUS: i32 = 13; // per own pawn next to the king
const SHIELD_FRONT: i32 = 8; // per own pawn in front of the king
const MOBILITY_UNIT: i32 = 2;
const TEMPO: i32 = 10;

/// Centralisation, in centipawns, indexed from White's a1. Shallow on purpose:
/// in three-check the king hunt dominates, and a piece on the rim that points
/// at a king is worth more than a beautifully centralised one that does not.
#[rustfmt::skip]
const CENTRE: [i32; 64] = [
    -16, -10,  -5,  -2,  -2,  -5, -10, -16,
    -10,  -4,   2,   5,   5,   2,  -4, -10,
     -5,   2,   7,  10,  10,   7,   2,  -5,
     -2,   5,  10,  13,  13,  10,   5,  -2,
     -2,   5,  10,  13,  13,  10,   5,  -2,
     -5,   2,   7,  10,  10,   7,   2,  -5,
    -10,  -4,   2,   5,   5,   2,  -4, -10,
    -16, -10,  -5,  -2,  -2,  -5, -10, -16,
];

/// A pawn on the seventh is a promotion threat, but in three-check the more
/// relevant fact is that pawns are the cheapest way to close a line to a king.
#[rustfmt::skip]
const PAWN_RANK: [i32; 8] = [0, 0, 3, 8, 15, 26, 44, 0];

#[inline]
fn sq_index(sq: Square, color: Color) -> usize {
    let i = usize::from(sq);
    if color == Color::White {
        i
    } else {
        i ^ 56 // mirror ranks; files are symmetric in these tables
    }
}

/// Value of a remaining-check counter. Lower is better: it means fewer checks
/// this side still needs to deliver.
fn check_progress_value(remaining: u8) -> i32 {
    match remaining {
        3 => 0,
        2 => CHECK_PROGRESS_2,
        1 => CHECK_PROGRESS_1,
        _ => 0, // zero is terminal; the search handles it before eval
    }
}

/// Evaluate from the side to move's point of view (negamax convention).
pub fn evaluate(pos: &ThreeCheck, flags: &EvalFlags) -> i32 {
    if pos.is_game_over() {
        return terminal_eval(pos);
    }

    let board = pos.board();
    let mut raw = side_score(board, Color::White, flags) - side_score(board, Color::Black, flags);

    if flags.check_progress {
        if let Some(checks) = pos.remaining_checks() {
            let white = check_progress_value(checks.white.into());
            let black = check_progress_value(checks.black.into());
            raw += white - black;
        }
    }

    let stm = if pos.turn() == Color::White { raw } else { -raw };
    stm + TEMPO
}

fn terminal_eval(pos: &ThreeCheck) -> i32 {
    let outcome = if pos.is_variant_end() { pos.variant_outcome() } else { pos.outcome() };
    match outcome {
        Outcome::Known(KnownOutcome::Decisive { winner }) => {
            if winner == pos.turn() {
                20_000
            } else {
                -20_000
            }
        }
        _ => 0,
    }
}

fn side_score(board: &Board, us: Color, flags: &EvalFlags) -> i32 {
    let mut score = 0;

    if flags.material {
        for role in [Role::Pawn, Role::Knight, Role::Bishop, Role::Rook, Role::Queen] {
            let count = (board.by_color(us) & board.by_role(role)).count() as i32;
            score += count * piece_value(role);
        }
    }

    if flags.king_pressure {
        score += attack_pressure(board, us);
    }

    if flags.open_lines {
        score -= line_danger(board, us);
    }

    if flags.pawn_shield {
        if let Some(king) = board.king_of(us) {
            let adjacent = attacks::king_attacks(king) & board.by_color(us) & board.pawns();
            score += SHIELD_BONUS * adjacent.count() as i32;
            // Pawns on the two forward diagonals: the squares a check would
            // otherwise travel through.
            let front = attacks::pawn_attacks(us, king) & board.by_color(us) & board.pawns();
            score += SHIELD_FRONT * front.count() as i32;
        }
    }

    if flags.mobility {
        let ours = board.by_color(us);
        let mut squares = 0i32;
        for sq in ours & !board.pawns() & !board.kings() {
            squares += (board.attacks_from(sq) & !ours).count() as i32;
        }
        score += MOBILITY_UNIT * squares;
    }

    if flags.pst {
        for sq in board.by_color(us) & !board.pawns() & !board.kings() {
            score += CENTRE[sq_index(sq, us)];
        }
        for sq in board.by_color(us) & board.pawns() {
            let rank = sq_index(sq, us) / 8;
            score += PAWN_RANK[rank];
        }
    }

    score
}

/// How much latent checking power `us` has against the enemy king.
///
/// A slider is "aligned" with a king when they share a rank, file or diagonal.
/// If the ray between them is empty the king is in check; if it holds exactly
/// one piece that piece is a fuse — capture it, move it, or pin it and a check
/// follows. This is deliberately a *line* measure rather than a legal-move
/// count: it is cheap enough to run at every leaf, and the search finds the
/// actual tactical sequence.
fn attack_pressure(board: &Board, us: Color) -> i32 {
    let Some(king) = board.king_of(!us) else {
        return 0;
    };
    let occ = board.occupied();
    let mut score = 0;
    for from in board.by_color(us) & !board.pawns() & !board.kings() {
        let Some(piece) = board.piece_at(from) else { continue };
        let weight = match piece.role {
            Role::Queen => PRESSURE_QUEEN,
            Role::Rook => PRESSURE_ROOK,
            Role::Bishop => PRESSURE_BISHOP,
            _ => 0,
        };
        if weight == 0 {
            continue;
        }
        let ray = attacks::ray(from, king);
        if ray.is_empty() {
            continue;
        }
        // A king is never in check on its own turn in a legal position, so an
        // empty ray normally means the *other* side is to move; still, score it
        // as maximally pressurised because it is a check in waiting.
        score += match (ray & occ).count() {
            0 => weight * 2,
            1 => weight,
            2 => weight / 3,
            _ => 0,
        };
    }
    score
}

/// How exposed our king is to the opponent's sliders. Same geometry as
/// `attack_pressure`, weighted separately so "keep the diagonals closed" can be
/// ablated as its own idea.
fn line_danger(board: &Board, us: Color) -> i32 {
    let Some(king) = board.king_of(us) else {
        return 0;
    };
    let occ = board.occupied();
    let mut score = 0;
    for from in board.by_color(!us) & !board.pawns() & !board.kings() {
        let Some(piece) = board.piece_at(from) else { continue };
        let weight = match piece.role {
            Role::Queen => DANGER_QUEEN,
            Role::Rook => DANGER_ROOK,
            Role::Bishop => DANGER_BISHOP,
            _ => 0,
        };
        if weight == 0 {
            continue;
        }
        let ray = attacks::ray(from, king);
        if ray.is_empty() {
            continue;
        }
        score += match (ray & occ).count() {
            0 => weight * 3, // already checking / one tempo from it
            1 => weight * 2, // one capture or move from a check
            2 => weight,
            _ => 0,
        };
    }
    score
}

/// `(white_checks_available, black_checks_available)`: the number of legal
/// checking moves each side would have if it were their turn.
///
/// This is the expensive, exact version of `attack_pressure`, used by the UI's
/// "why?" panel and by tests that check the eval is measuring what it claims.
pub fn checks_available_both(pos: &ThreeCheck) -> (u32, u32) {
    fn count(pos: &ThreeCheck) -> u32 {
        if pos.is_game_over() {
            return 0;
        }
        pos.legal_moves()
            .iter()
            .filter(|mv| crate::gives_check(pos, **mv))
            .count() as u32
    }

    let stm = count(pos);
    let other = pos.clone().swap_turn().map(|swapped| count(&swapped)).unwrap_or(0);
    if pos.turn() == Color::White {
        (stm, other)
    } else {
        (other, stm)
    }
}
