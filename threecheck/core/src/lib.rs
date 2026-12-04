//! Fast three-check chess core, exposed to Python as `threecheck_core`.
//!
//! This is the 3-Check sibling of `atomic_core`. The board rules come from
//! `shakmaty::variant::ThreeCheck`, the same implementation Lichess runs, so
//! the counter semantics are borrowed rather than reimplemented:
//!
//! * every move that leaves the opponent in check decrements *the mover's*
//!   remaining-check counter,
//! * a double check still counts as **one** check,
//! * when a player's counter reaches zero the game ends immediately, and
//! * checkmate and stalemate still end the game in the ordinary way.
//!
//! The search and evaluation are 3-check-native rather than a standard-chess
//! engine with a score tweak: checks are the win condition, so they are a
//! forcing resource and the evaluation has to price them.

pub mod eval;
pub mod search;

use pyo3::exceptions::{PyIndexError, PyValueError};
use pyo3::prelude::*;
use shakmaty::fen::Fen;
use shakmaty::uci::UciMove;
use shakmaty::variant::ThreeCheck;
use shakmaty::{CastlingMode, Color, EnPassantMode, Position};

use eval::EvalFlags;
use search::Searcher;

const STARTPOS: &str = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 3+3 0 1";

fn parse_position(fen: &str) -> PyResult<ThreeCheck> {
    let parsed: Fen = fen
        .parse()
        .map_err(|e| PyValueError::new_err(format!("bad FEN {fen:?}: {e}")))?;
    parsed
        .into_position(CastlingMode::Standard)
        .map_err(|e| PyValueError::new_err(format!("illegal position {fen:?}: {e}")))
}

/// Whether `mv` leaves the opponent in check.
///
/// shakmaty 0.30.x keeps its `gives_check` helper private on `Chess`, so the
/// core carries the three-line version itself. It is used for move ordering,
/// quiescence and the "what checks do I have?" API.
pub(crate) fn gives_check(pos: &ThreeCheck, mv: shakmaty::Move) -> bool {
    let mut child = pos.clone();
    child.play_unchecked(mv);
    child.is_check()
}

/// A three-check position with an undo stack.
#[pyclass(name = "Board")]
#[derive(Clone)]
struct PyBoard {
    pos: ThreeCheck,
    history: Vec<ThreeCheck>,
}

#[pymethods]
impl PyBoard {
    #[new]
    #[pyo3(signature = (fen = None))]
    fn new(fen: Option<&str>) -> PyResult<Self> {
        let pos = parse_position(fen.unwrap_or(STARTPOS))?;
        Ok(Self { pos, history: Vec::new() })
    }

    /// FEN of the current position, including the `w+b` remaining-check field.
    fn fen(&self) -> String {
        Fen::from_position(&self.pos, EnPassantMode::Legal).to_string()
    }

    /// Legal moves in UCI notation.
    fn legal_moves(&self) -> Vec<String> {
        self.pos
            .legal_moves()
            .iter()
            .map(|m| UciMove::from_standard(*m).to_string())
            .collect()
    }

    /// Legal moves that give check, in UCI notation. The training UI uses this
    /// to answer "what checks do I have?" without trusting a JavaScript
    /// reimplementation of the rules.
    fn checking_moves(&self) -> Vec<String> {
        self.pos
            .legal_moves()
            .iter()
            .filter(|m| gives_check(&self.pos, **m))
            .map(|m| UciMove::from_standard(*m).to_string())
            .collect()
    }

    /// True if White is to move.
    fn turn_white(&self) -> bool {
        self.pos.turn() == Color::White
    }

    /// Play a UCI move. Raises if the move is not legal here.
    fn push(&mut self, uci: &str) -> PyResult<()> {
        let parsed: UciMove = uci
            .parse()
            .map_err(|e| PyValueError::new_err(format!("bad UCI {uci:?}: {e}")))?;
        let mv = parsed
            .to_move(&self.pos)
            .map_err(|e| PyValueError::new_err(format!("illegal move {uci:?}: {e}")))?;
        self.history.push(self.pos.clone());
        self.pos.play_unchecked(mv);
        Ok(())
    }

    /// Undo the last move.
    fn pop(&mut self) -> PyResult<()> {
        self.pos = self
            .history
            .pop()
            .ok_or_else(|| PyIndexError::new_err("move stack is empty"))?;
        Ok(())
    }

    fn is_game_over(&self) -> bool {
        self.pos.is_game_over()
    }

    /// True when the game ended because somebody delivered their third check.
    fn is_variant_end(&self) -> bool {
        self.pos.is_variant_end()
    }

    /// True if the side to move is in check.
    fn is_check(&self) -> bool {
        self.pos.is_check()
    }

    /// `(white_remaining, black_remaining)` — checks each side still needs.
    fn remaining_checks(&self) -> (u8, u8) {
        let checks = self.pos.remaining_checks().expect("threecheck has counters");
        (checks.white.into(), checks.black.into())
    }

    /// "1-0", "0-1", "1/2-1/2", or None while the game is running.
    fn result(&self) -> Option<String> {
        if !self.pos.is_game_over() {
            return None;
        }
        Some(format!("{}", self.pos.outcome()))
    }

    fn ply(&self) -> usize {
        self.history.len()
    }

    fn copy(&self) -> Self {
        self.clone()
    }

    fn __repr__(&self) -> String {
        format!("<threecheck_core.Board '{}'>", self.fen())
    }
}

/// Count legal move paths of `depth` plies from `fen`.
///
/// The correctness gate: these numbers must match Fairy-Stockfish's
/// `go perft` under `UCI_Variant=3check` exactly.
#[pyfunction]
#[pyo3(signature = (fen, depth))]
fn perft(fen: &str, depth: u32) -> PyResult<u64> {
    Ok(shakmaty::perft(&parse_position(fen)?, depth))
}

/// Per-root-move perft breakdown, for bisecting a movegen mismatch.
#[pyfunction]
#[pyo3(signature = (fen, depth))]
fn perft_divide(fen: &str, depth: u32) -> PyResult<Vec<(String, u64)>> {
    let pos = parse_position(fen)?;
    if depth == 0 {
        return Ok(Vec::new());
    }
    let mut out = Vec::new();
    for mv in pos.legal_moves().iter() {
        let mut child = pos.clone();
        child.play_unchecked(*mv);
        let count = if depth == 1 { 1 } else { shakmaty::perft(&child, depth - 1) };
        out.push((UciMove::from_standard(*mv).to_string(), count));
    }
    out.sort();
    Ok(out)
}

/// M1: alpha-beta over a three-check-native handcrafted evaluation.
///
/// `terms` selects which evaluation terms are live, which is how the ablation
/// experiments are run — `Engine(terms=["material"])` is the material-only
/// control, `Engine(terms=[...all but "king_pressure"...])` isolates the
/// check-pressure term.
#[pyclass(name = "Engine")]
struct PyEngine {
    searcher: Searcher,
}

#[pymethods]
impl PyEngine {
    #[new]
    #[pyo3(signature = (terms = None, tt_mb = 64, quiescence = true))]
    fn new(terms: Option<Vec<String>>, tt_mb: usize, quiescence: bool) -> PyResult<Self> {
        let flags = match terms {
            None => EvalFlags::default(),
            Some(names) => {
                let mut flags = EvalFlags::NONE;
                for name in &names {
                    if !flags.enable(name) {
                        return Err(PyValueError::new_err(format!(
                            "unknown eval term {name:?}; known: material, check_progress, \
                             king_pressure, open_lines, pawn_shield, mobility, pst"
                        )));
                    }
                }
                flags
            }
        };
        let mut searcher = Searcher::new(flags, tt_mb);
        searcher.quiescence = quiescence;
        Ok(Self { searcher })
    }

    /// The evaluation terms this engine has switched on.
    #[getter]
    fn terms(&self) -> Vec<&'static str> {
        self.searcher.flags.names()
    }

    /// Search `fen` under a node budget.
    ///
    /// Returns `(best_move_uci, score_cp, depth, nodes)` where the score is
    /// from the side to move's point of view. `best_move_uci` is None only if
    /// the position has no legal moves (mate or stalemate).
    #[pyo3(signature = (fen, nodes = 100_000, depth = 64))]
    fn search(
        &mut self,
        fen: &str,
        nodes: u64,
        depth: u32,
    ) -> PyResult<(Option<String>, i32, u32, u64)> {
        let pos = parse_position(fen)?;
        let result = self.searcher.go(&pos, nodes, depth);
        let best = result
            .best
            .map(|mv| UciMove::from_standard(mv).to_string());
        Ok((best, result.score, result.depth, result.nodes))
    }

    /// Static evaluation in centipawns, from the side to move's point of view.
    fn evaluate(&self, fen: &str) -> PyResult<i32> {
        Ok(eval::evaluate(&parse_position(fen)?, &self.searcher.flags))
    }

    /// Same, but always from White's point of view — easier to eyeball.
    fn evaluate_white(&self, fen: &str) -> PyResult<i32> {
        let pos = parse_position(fen)?;
        Ok(search::score_for_white(&pos, eval::evaluate(&pos, &self.searcher.flags)))
    }

    /// Static count of checks available against each king from `fen`.
    ///
    /// `(white_checks_available, black_checks_available)`: how many distinct
    /// legal checking moves each side has if it were their turn. Exposed for
    /// the "why?" panel and for checking that the eval term is measuring what
    /// it claims to measure.
    fn checks_available(&self, fen: &str) -> PyResult<(u32, u32)> {
        let pos = parse_position(fen)?;
        Ok(eval::checks_available_both(&pos))
    }

    /// Drop the transposition table and history heuristics. Called between
    /// games so one game cannot leak information into the next.
    fn clear(&mut self) {
        self.searcher.clear();
    }
}

#[pymodule]
fn threecheck_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<PyBoard>()?;
    m.add_class::<PyEngine>()?;
    m.add_function(wrap_pyfunction!(perft, m)?)?;
    m.add_function(wrap_pyfunction!(perft_divide, m)?)?;
    m.add("STARTPOS", STARTPOS)?;
    m.add(
        "EVAL_TERMS",
        vec![
            "material",
            "check_progress",
            "king_pressure",
            "open_lines",
            "pawn_shield",
            "mobility",
            "pst",
        ],
    )?;
    Ok(())
}
