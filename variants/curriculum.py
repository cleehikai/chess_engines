"""Curated learning material for the two variants.

This is deliberately hand-written rather than generated: the point of the Learn
tab is to explain *why* a move works in the variant, and that explanation is
the part a puzzle corpus cannot supply. Each skill maps to the theme tags the
puzzle miners emit, so "read the lesson" and "drill the skill" are one click
apart.

The diagrams are FENs. The server validates them before serving; a broken
diagram is a content bug, not a rendering bug.
"""

from __future__ import annotations

ATOMIC = {
    "key": "atomic",
    "name": "Atomic",
    "tagline": "A capture is an explosion. The king dies if it is caught in one.",
    "colour": "#d97757",
    "rules": [
        "On a capture, the captured piece, the capturing piece, and every "
        "non-pawn piece on the eight neighbouring squares are destroyed. Pawns "
        "are immune to the blast.",
        "A king cannot capture (it would destroy itself), and two kings may sit "
        "next to each other without giving check.",
        "You may not make a capture that explodes your own king — but you may "
        "move a pinned piece or ignore check if the move explodes the enemy king "
        "first. That ends the game immediately.",
        "En passant explodes around the square the capturing pawn lands on.",
        "You win by exploding the enemy king, or by ordinary checkmate.",
    ],
    "principles": [
        {
            "title": "Safety is not local",
            "text": "A king dies to a capture two squares away, by a piece that "
                    "never attacked it. Asking 'how many pieces attack my king' "
                    "measures the wrong thing; ask 'which of my own pieces are "
                    "next to my king, and can they be captured'.",
        },
        {
            "title": "Pawns survive blasts, not captures",
            "text": "Pawns are immune to blast damage: they survive explosions "
                    "centred on adjacent squares, and they are the only pieces "
                    "that do. But a pawn on the king's ring can still be "
                    "captured, and capturing it explodes the king just like any "
                    "other capture. Treat a ring pawn as a cheaper fuse and a "
                    "line blocker, not as armour.",
        },
        {
            "title": "Material is compressed",
            "text": "Atomic values are flatter than standard values (a bishop is "
                    "worth clearly more than a knight), and position dominates. "
                    "A queen can be worth less than a well-placed fuse.",
        },
        {
            "title": "Short games, early decisions",
            "text": "The median atomic game is around 30 ply. Most errors happen "
                    "before move ten, and the opening is a tactical minefield "
                    "rather than a positional rehearsal.",
        },
    ],
    "skills": [
        {
            "id": "fuse-box",
            "name": "Your king is a fuse box",
            "level": "Core",
            "summary": "Count your own pieces next to your king. Each one is a "
                       "fuse an enemy capture can light; a pawn is a cheaper "
                       "fuse, not a safe square.",
            "why": "This is the single biggest difference from standard chess. "
                   "The engine's `king_blast` term prices non-pawn fuses, and "
                   "`pawn_shield` prices the line-blocking value of pawns — but "
                   "both are fuses when captured. A knight on f2 next to a king "
                   "on e1 is not a defender; it is a bomb with a short fuse. A "
                   "pawn there is cheaper for the opponent to take, and taking "
                   "it still explodes the king. The same piece one square "
                   "further away is often fine.",
            "cues": [
                "Before every move, name the pieces on the eight squares around "
                "your king.",
                "For each one, ask: can any enemy piece capture it right now?",
                "If yes, that is a lit fuse. Move it, block the capture square, "
                "or make a bigger threat.",
                "A pawn on the ring is a cheaper fuse, not a safe square. "
                "Prefer it to a knight, and prefer neither.",
            ],
            "mistakes": [
                "Developing a knight to f3/f6 next to a castled king and calling "
                "it development.",
                "Trading the last pawn on the ring for a piece and thinking the "
                "king is now safer.",
                "Defending the king with a rook on the same ring as the king.",
                "Thinking a pawn cannot be a fuse because it is immune to the "
                "blast. It can be captured; the explosion still catches the king.",
            ],
            "themes": ["own-king-in-blast", "king-blast"],
            "diagrams": [
                {
                    "fen": "4kr2/8/8/8/8/8/5N2/4K3 w - - 0 1",
                    "caption": "The knight on f2 is a lit fuse",
                    "note": "The rook on f8 can take it. The knight dies, the "
                            "rook dies, and the blast on f2 touches e1: the "
                            "white king explodes. The knight is not defending; "
                            "it is the reason the position is lost.",
                    "marks": {"f2": "fuse", "e1": "ring"},
                },
                {
                    "fen": "5r1k/8/8/8/8/8/3P1P2/4K3 b - - 0 1",
                    "caption": "The pawn does not save the king",
                    "note": "Rxf2 captures a pawn, but the explosion is centred "
                            "on f2 and e1 is adjacent: the white king dies. "
                            "Pawns survive blasts centred elsewhere; they do not "
                            "make a ring square safe. A pawn on the ring is a "
                            "cheaper fuse, not armour.",
                    "marks": {"f2": "fuse", "e1": "ring"},
                },
            ],
            "drill": {"theme": "own-king-in-blast", "label": "Drill own-king-in-blast"},
        },
        {
            "id": "blast-forks",
            "name": "Blast forks and the real exchange",
            "level": "Intermediate",
            "summary": "A capture can win several pieces at once. Score the whole "
                       "radius, not just victim-minus-attacker.",
            "why": "MVV-LVA is wrong in atomic. The capturer always dies, and so "
                   "does every non-pawn around the landing square. A capture "
                   "that takes a queen but also your own rook and bishop is a "
                   "loss. The engine orders captures by `blast_gain`, the net "
                   "material left after the smoke clears.",
            "cues": [
                "Before a capture, list every piece in the eight squares around "
                "the landing square.",
                "Subtract your own losses, add the enemy losses, then subtract "
                "the capturing piece.",
                "Look for captures that catch two enemy pieces and none of "
                "yours — the atomic fork.",
                "A sacrifice is only a sacrifice if the explosion leaves you "
                "better.",
            ],
            "mistakes": [
                "Recapturing automatically and detonating your own structure.",
                "Taking a defended piece that sits next to your own king.",
                "Missing that the landing square itself is part of the blast.",
            ],
            "themes": ["blast-fork", "sacrifice", "king-blast"],
            "diagrams": [
                {
                    "fen": "4k3/3R4/3n4/2K5/8/8/8/8 w - - 0 1",
                    "caption": "The capture is illegal, not clever",
                    "note": "Rxd6 takes the knight and explodes the rook, but "
                            "d6 is next to the white king on c5. The explosion "
                            "would kill White's own king, so the move does not "
                            "exist. This is the atomic version of a pin that "
                            "you are not allowed to break.",
                },
            ],
            "drill": {"theme": "blast-fork", "label": "Drill blast forks"},
        },
        {
            "id": "defensive-diffusion",
            "name": "Defensive diffusion",
            "level": "Intermediate",
            "summary": "When a fuse is lit, the answer is often to move the fuse, "
                       "not to defend it.",
            "why": "Because the attacker's capturing piece dies too, a defended "
                   "fuse is still a fuse: the attacker may be happy to trade a "
                   "knight for the explosion that kills your king. The reliable "
                   "defences are to remove the non-pawn from the ring, block the "
                   "capture square, or create a counter-threat that ends the "
                   "game first.",
            "cues": [
                "Move the threatened piece off the king's ring if it can stay "
                "useful one square away.",
                "Put a pawn on the capture square if that blocks the attacker.",
                "Count the attacker's material loss: sometimes the 'threat' is "
                "not real because the explosion costs them too much.",
                "Look for a faster win. In atomic, the initiative is worth more "
                "than a defended piece.",
            ],
            "mistakes": [
                "Defending a fuse with another piece on the same ring.",
                "Assuming a capture is bad for the opponent because it loses "
                "material — it may win the game.",
                "Forgetting that the attacking piece can be a pawn.",
            ],
            "themes": ["defensive-diffusion", "own-king-in-blast"],
            "diagrams": [],
            "drill": {"theme": "defensive-diffusion", "label": "Drill defensive diffusion"},
        },
        {
            "id": "quiet-atomic",
            "name": "Quiet moves and prophylaxis",
            "level": "Advanced",
            "summary": "Not every atomic move is a capture. The best move is often "
                       "the one that removes the opponent's next explosion.",
            "why": "atomic engines search captures deeply, so the positions where "
                   "a quiet move wins are exactly the ones a capture-only view "
                   "misses. The trainer's `quiet` theme is the largest single "
                   "slice of the atomic corpus: positions where the only move "
                   "that holds is not a capture and does not give check.",
            "cues": [
                "If every capture loses, stop looking at captures.",
                "Ask what the opponent's next explosion is, then take the fuse "
                "away before it is lit.",
                "A quiet king move off the ring can be worth more than a piece.",
                "In a race, count tempi: who explodes first?",
            ],
            "mistakes": [
                "Forcing a capture because it is the most active-looking move.",
                "Ignoring a slow move because it does not win material.",
            ],
            "themes": ["quiet", "no-capture-fortress"],
            "diagrams": [],
            "drill": {"theme": "quiet", "label": "Drill quiet moves"},
        },
        {
            "id": "opening-mines",
            "name": "Opening mines",
            "level": "Core",
            "summary": "The first ten moves decide most atomic games. Learn the "
                       "fuse patterns, not a long book.",
            "why": "There is almost no published atomic theory, and the tactics "
                   "are short and repeatable. The corpus tags opening traps, and "
                   "the book indexes the lines the field actually plays. Learning "
                   "a handful of patterns is worth more than memorising moves.",
            "cues": [
                "Do not put a non-pawn next to your king in the first ten moves.",
                "Watch captures on f2/f7 and c2/c7: they often catch the king's "
                "ring.",
                "After 1.e4, the e-file and the a2-g8 diagonal are the first "
                "things to inspect.",
                "If you are lost in the opening, the answer is usually a fuse, "
                "not a development move.",
            ],
            "mistakes": [
                "Playing a standard-chess opening on autopilot.",
                "Developing the queen to a square that puts a fuse next to the "
                "king.",
            ],
            "themes": ["opening-trap", "king-blast"],
            "diagrams": [],
            "drill": {"theme": "opening-trap", "label": "Drill opening traps"},
        },
        {
            "id": "conversion",
            "name": "Converting a winning explosion",
            "level": "Advanced",
            "summary": "When you are winning, the danger is the counter-blast, not "
                       "the material count.",
            "why": "Atomic comebacks are fast: a single capture can flip a "
                   "position. Conversion means removing your own fuses and "
                   "keeping the opponent's king on a ring before you collect.",
            "cues": [
                "Before collecting material, check your own king's ring.",
                "Trade the pieces that can capture your fuses, not the ones that "
                "cannot.",
                "In endgames, pawns are disproportionately strong because they "
                "survive blasts.",
                "A king and pawn can beat a lone king; a king and knight may not "
                "be able to make progress safely.",
            ],
            "mistakes": [
                "Grabbing material while your own king is one capture from "
                "exploding.",
                "Trading into an endgame without checking whether you can "
                "actually win it.",
            ],
            "themes": ["tb-conversion", "long", "promotion"],
            "diagrams": [],
            "drill": {"theme": "tb-conversion", "label": "Drill conversion"},
        },
    ],
    "glossary": [
        ("Fuse", "A non-pawn piece on one of the eight squares next to a king. "
                 "An enemy capture of that piece explodes the king."),
        ("Lit fuse", "A fuse the opponent can capture immediately."),
        ("Blast radius", "The landing square plus the eight neighbouring squares. "
                         "Pawns in the radius survive; every other piece dies."),
        ("Blast gain", "Net material swing of a capture after the explosion "
                       "resolves. The atomic replacement for MVV-LVA."),
        ("Own-king-in-blast", "A capture that would explode your own king; illegal."),
        ("Regicidal move", "A move that ignores check or a pin because it explodes "
                           "the enemy king first. Legal and immediately winning."),
    ],
    "references": [
        ("Lichess atomic rules", "https://lichess.org/variant/atomic"),
        ("Atomic chess (Wikipedia)", "https://en.wikipedia.org/wiki/Atomic_chess"),
        ("Pav (2025), Inferring Piece Value in Chess and Chess Variants",
         "https://arxiv.org/abs/2501.04823"),
        ("atomic lab research notes", "atomic/docs/research-notes.md"),
    ],
    "quizzes": [
        {
            "fen": "4kr2/8/8/8/8/8/5N2/4K3 w - - 0 1",
            "question": "Which white piece is a lit fuse?",
            "options": ["The king", "The knight on f2", "Nothing — the position is safe"],
            "answer": 1,
            "explain": "The rook on f8 attacks f2. Capturing the knight explodes "
                       "f2 and catches the king on e1.",
        },
        {
            "fen": "4k3/3R4/3n4/2K5/8/8/8/8 w - - 0 1",
            "question": "May White play Rxd6?",
            "options": ["Yes, it wins a knight", "No, it explodes White's own king"],
            "answer": 1,
            "explain": "d6 is next to the white king on c5, so the explosion kills "
                       "White's king. The move is illegal.",
        },
    ],
}


THREECHECK = {
    "key": "3check",
    "name": "3-Check",
    "tagline": "Give check three times and you win. A check is not a tactic; it is the score.",
    "colour": "#5c9ded",
    "rules": [
        "Each side starts with three checks to give. A move that leaves the "
        "opponent in check reduces the mover's counter by one.",
        "A double check counts as one check, not two.",
        "The moment a player's counter reaches zero they win, even if the "
        "opponent has more material or a mating attack.",
        "Checkmate and stalemate still end the game in the ordinary way.",
        "You must still answer check. A counter-check is legal only if it also "
        "resolves the check (by capturing, blocking, or moving the king).",
    ],
    "principles": [
        {
            "title": "Checks are currency",
            "text": "One check is worth roughly two pawns early; two checks can "
                    "be worth almost a queen. A queen sacrifice that gives check "
                    "is often correct because it advances a win condition that "
                    "material cannot buy back.",
        },
        {
            "title": "Close your lines",
            "text": "The fastest way to lose is an open diagonal to your king. "
                    "Rensch's first rule is to keep those diagonals closed; open "
                    "files are second, because they take longer to open but are "
                    "just as fatal.",
        },
        {
            "title": "Never allow consecutive checks",
            "text": "Back-to-back checks are the practical form of a forced win. "
                    "It is usually worth material to stop the sequence, and "
                    "almost never worth material to allow it.",
        },
        {
            "title": "The queen gets two",
            "text": "Unless she can be captured immediately or is absolutely "
                    "pinned, a queen that gives one check can give a second. "
                    "That makes an unchecked queen near your king a two-check "
                    "threat, not a one-check threat.",
        },
    ],
    "skills": [
        {
            "id": "counters",
            "name": "Counters are score",
            "level": "Core",
            "summary": "Track both counters at every move. A one-check lead is a "
                       "winning advantage, not a small plus.",
            "why": "The engine's `check_progress` term is deliberately large: "
                   "needing one check while the opponent needs three is worth "
                   "more than most material. Most beginners play standard chess "
                   "and only notice the counter when it is too late.",
            "cues": [
                "Say the counters out loud before every move: 'I need two, they "
                "need three.'",
                "If you are one check from winning, look for every check — even "
                "a queen sacrifice.",
                "If the opponent is one check from winning, every move must "
                "address their checks.",
                "Do not trade into a 'good' position while ignoring the counter.",
            ],
            "mistakes": [
                "Playing a beautiful standard-chess move that allows a check.",
                "Forgetting that the third check wins even without mate.",
                "Assuming a material lead matters more than a two-check lead.",
            ],
            "themes": ["counter-management", "third-check"],
            "diagrams": [
                {
                    "fen": "7k/8/8/8/8/8/6Q1/K7 w - - 1+3 0 1",
                    "caption": "One check left, and it is the whole game",
                    "note": "White needs one more check. Qh1+ is not mate, but it "
                            "is the third check, so the game ends immediately. "
                            "Material and king safety are irrelevant.",
                    "marks": {"g2": "hint", "h1": "hint"},
                },
            ],
            "drill": {"theme": "third-check", "label": "Drill third checks"},
        },
        {
            "id": "lines",
            "name": "Close the diagonals",
            "level": "Core",
            "summary": "Every open diagonal to your king is a highway for a "
                       "checking piece. Close it before it is used.",
            "why": "Bishops and queens give checks along diagonals without "
                   "needing a capture. `1.d4?` is already risky because `...e5!` "
                   "opens the a5-e1 diagonal; the Sicilian is popular because it "
                   "keeps Black's diagonals closed, but `2...Nc6??` still walks "
                   "into a forced sequence.",
            "cues": [
                "After every pawn move, check the diagonals it opens toward "
                "both kings.",
                "Keep a pawn on the long diagonal in front of your castled king.",
                "Do not put a piece on a square where moving it opens a line to "
                "your king.",
                "Open files are the second warning; rooks need pawn trades, so "
                "they are slower but just as deadly.",
            ],
            "mistakes": [
                "Pushing the f-pawn in front of a castled king.",
                "Trading the pawn that blocks the bishop's line to your king.",
                "Developing a bishop to a square that is actually a check on "
                "your own king.",
            ],
            "themes": ["opening-lines", "king-lines"],
            "diagrams": [
                {
                    "fen": "rnbqk1nr/pppp1ppp/8/4P3/1b6/8/PPP1PPPP/RNBQKBNR w KQkq - 3+2 1 3",
                    "caption": "The a5-e1 diagonal, one move after 1.d4",
                    "note": "1.d4? e5! 2.dxe5 Bb4+ — Black's first check comes "
                            "on move two because the d-pawn left the diagonal. "
                            "White must block or move the king, and Black's "
                            "initiative is already worth more than the pawn.",
                },
                {
                    "fen": "r1bqkbnr/pp1ppppp/2n5/2p5/2B1P3/8/PPPP1PPP/RNBQK1NR w KQkq - 3+3 2 3",
                    "caption": "The Sicilian trap: 2...Nc6??",
                    "note": "Black has kept the c8-h3 diagonal closed, but the "
                            "knight on c6 does not stop Bxf7+!. After Kxf7, "
                            "Qh5+ is the second check and the queen is coming "
                            "for the third. Black should have played 2...e6.",
                },
            ],
            "drill": {"theme": "king-lines", "label": "Drill king lines"},
        },
        {
            "id": "forcing",
            "name": "Consecutive checks",
            "level": "Intermediate",
            "summary": "One check is a tempo; two in a row is a forced win. Learn "
                       "to spot and stop the sequence.",
            "why": "The search extends checks by a ply because they are forcing. "
                   "Human play works the same way: each check narrows the "
                   "opponent's replies, and the third one ends the game. A "
                   "checking sequence can sacrifice several pieces and still be "
                   "correct.",
            "cues": [
                "When you give check, plan the second check before you play the "
                "first.",
                "Count the opponent's legal replies. If there is only one, the "
                "next check is nearly forced.",
                "A check that can be captured is not a check; verify the queen "
                "or rook is defended.",
                "When defending, stop the *sequence*, not the individual check.",
            ],
            "mistakes": [
                "Giving a 'random check' with no follow-up.",
                "Allowing a check because it 'only' wins a pawn.",
                "Forgetting that a double check counts once.",
            ],
            "themes": ["forcing-checks", "check"],
            "diagrams": [
                {
                    "fen": "4k3/8/8/7Q/8/8/8/4K3 b - - 2+3 0 1",
                    "caption": "The queen has already given one; she gets her second",
                    "note": "Black must move the king. Wherever it goes, the "
                            "queen can reach another checking square or sacrifice "
                            "for the blocker. This is why an unopposed queen "
                            "near the king is a two-check threat.",
                },
            ],
            "drill": {"theme": "forcing-checks", "label": "Drill forcing checks"},
        },
        {
            "id": "queen",
            "name": "The queen gets her two",
            "level": "Intermediate",
            "summary": "Treat a queen check as two checks unless she can be taken "
                       "or is absolutely pinned.",
            "why": "A queen can almost always find a second check: move closer, "
                   "capture the blocker, or check from another angle. That makes "
                   "queen checks disproportionately valuable and queen sacrifices "
                   "for checks real.",
            "cues": [
                "If the opponent's queen gives check and you cannot capture her "
                "immediately, assume the second check is coming.",
                "When your queen checks, look for the follow-up before you "
                "commit.",
                "A pinned queen is the exception; check whether the pin line has "
                "a checking square.",
                "Defend by capturing the queen, blocking with a checking move, or "
                "winning first.",
            ],
            "mistakes": [
                "Allowing a queen check because it 'only' costs a pawn.",
                "Assuming a queen trade solves the attack.",
            ],
            "themes": ["queen-check", "forcing-checks"],
            "diagrams": [],
            "drill": {"theme": "queen-check", "label": "Drill queen checks"},
        },
        {
            "id": "cross-check",
            "name": "Answer check with check",
            "level": "Advanced",
            "summary": "A checking move can also be a legal answer to check if it "
                       "captures, blocks, or moves the king out of the line.",
            "why": "This is a three-check-specific defensive resource. In standard "
                   "chess you answer check by escaping; here the escape can be a "
                   "counter-check, which keeps the initiative and may be your "
                   "own second or third check. Cross-checks are rare in the "
                   "current mined corpus, so this skill drills the broader "
                   "forcing-check theme: the habit of asking whether the block "
                   "can also give check is what transfers.",
            "cues": [
                "When in check, list captures, blocks, and king moves as usual.",
                "For each block, ask whether the blocking piece gives check.",
                "A block that checks is usually better than a passive block.",
                "If the counter-check is your third, it wins immediately.",
            ],
            "mistakes": [
                "Blocking passively when a checking block was available.",
                "Giving a counter-check that does not actually resolve the check.",
            ],
            "themes": ["forcing-checks", "check"],
            "diagrams": [],
            "drill": {"theme": "forcing-checks", "label": "Drill forcing checks"},
        },
        {
            "id": "mate",
            "name": "Mate still wins",
            "level": "Core",
            "summary": "Three checks is the headline, but checkmate ends the game "
                       "too — and it counts as a check on the way.",
            "why": "Many 3-check players forget ordinary mating patterns while "
                   "chasing counters. A back-rank mate is still mate, and a "
                   "checkmating move also decrements your counter, so it can be "
                   "your third check as well.",
            "cues": [
                "Before forcing the third check, see whether mate is available.",
                "Mating nets are often faster than check-chasing.",
                "A checkmate also counts as a check; do not avoid it because you "
                "wanted the counter.",
                "Watch for stalemate when the opponent is cornered.",
            ],
            "mistakes": [
                "Chasing a third check when mate is one move away.",
                "Forgetting that a king with no legal moves is stalemate, not "
                "a win.",
            ],
            "themes": ["mate"],
            "diagrams": [
                {
                    "fen": "6k1/5ppp/8/8/8/8/5PPP/3R2K1 w - - 3+3 0 1",
                    "caption": "Mate is also a check",
                    "note": "Rd8# is checkmate. It also counts as White's first "
                            "check. The win condition you take is the one that "
                            "ends the game first.",
                },
            ],
            "drill": {"theme": "mate", "label": "Drill mates"},
        },
        {
            "id": "conversion3",
            "name": "Converting a check lead",
            "level": "Advanced",
            "summary": "With a two-check lead, the danger is allowing one "
                       "consecutive sequence. Slow down and close the lines.",
            "why": "A two-check lead is large but not terminal. The opponent's "
                   "only counterplay is checks, so conversion is mostly about "
                   "removing their checking resources while you set up your "
                   "third.",
            "cues": [
                "Trade the opponent's queen and long-range pieces first.",
                "Put pawns in front of your king; do not open new lines.",
                "Do not rush the third check if it costs your last defender.",
                "If you are two checks up, a queen trade is usually good even "
                "if it costs material.",
            ],
            "mistakes": [
                "Opening your own king to chase a check.",
                "Allowing a queen check when you are one check from winning.",
            ],
            "themes": ["conversion", "counter-management"],
            "diagrams": [],
            "drill": {"theme": "conversion", "label": "Drill conversion"},
        },
    ],
    "glossary": [
        ("Counter", "The number of checks a side still needs to give. Both "
                    "start at three; a check decrements the giver's counter."),
        ("Third check", "The check that takes a counter to zero and ends the "
                        "game immediately."),
        ("Cross-check", "A move that answers check and gives check at the same "
                        "time, usually by blocking on a checking line."),
        ("Consecutive checks", "A sequence of checks with no quiet move between "
                               "them; the practical form of a forced win."),
        ("Checkmate", "Still a win. It also counts as a check."),
    ],
    "references": [
        ("Lichess 3-check rules", "https://lichess.org/variant/threeCheck"),
        ("Three-check chess (Wikipedia)", "https://en.wikipedia.org/wiki/Three-check_chess"),
        ("Rensch, 3-Check Chess Tips For Beginners",
         "https://www.chess.com/article/view/3-check-chess-tips-for-beginners"),
        ("Fairy-Stockfish NNUE networks", "https://fairy-stockfish.github.io/nnue/"),
    ],
    "quizzes": [
        {
            "fen": "7k/8/8/8/8/8/6Q1/K7 w - - 1+3 0 1",
            "question": "White needs one more check. What is the winning move?",
            "options": ["Qh1+", "Qb8+", "Kg2"],
            "answer": 0,
            "explain": "Qh1+ is the third check. It does not need to be mate; "
                       "the counter reaching zero ends the game.",
        },
        {
            "fen": "4k3/8/8/7Q/8/8/8/4K3 b - - 2+3 0 1",
            "question": "Black is in check from the queen on h5. What should "
                        "Black assume?",
            "options": ["The attack is over after the king moves",
                        "The queen can give a second check",
                        "White has used two checks"],
            "answer": 1,
            "explain": "Unless the queen can be captured immediately, she can "
                       "almost always give a second check. White has given one "
                       "check and has two left.",
        },
    ],
}


CURRICULUM = {"atomic": ATOMIC, "3check": THREECHECK}


def get(variant: str) -> dict:
    try:
        return CURRICULUM[variant]
    except KeyError:
        raise KeyError(f"unknown variant {variant!r}") from None
