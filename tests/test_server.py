import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from http.server import ThreadingHTTPServer
from unittest.mock import patch

import chess
import chess.engine
from mollychess.server import Handler, analyse_game, default_data_path, exploration_position, explain_move, game_continuation, game_replay, import_puzzle, main, move_assessment, parse_study_lines, position_pgn, review_candidate, score_details, stream_position


class AnalysisTests(unittest.TestCase):
    pgn = '[White "A"]\n[Black "B"]\n[Result "1-0"]\n\n1. e4 e5 2. Qh5 Nc6 3. Bc4 Nf6 4. Qxf7# 1-0'

    def test_position_pgn_roundtrips_setup_moves_and_finished_positions(self):
        black_start = "7k/8/8/8/8/8/P7/7K b - - 0 42"
        for fen, moves in ((chess.STARTING_FEN, []), (black_start, ["h8g8", "a2a4"]),
                           (chess.STARTING_FEN, ["f2f3", "e7e5", "g2g4", "d8h4"])):
            with self.subTest(fen=fen, moves=moves):
                text = position_pgn(fen, moves)
                game = chess.pgn.read_game(io.StringIO(text))
                self.assertFalse(game.errors)
                self.assertEqual(game.board().fen(), fen)
                self.assertEqual([move.uci() for move in game.mainline_moves()], moves)
                self.assertEqual(game.end().board().fen(), exploration_position(fen, moves)["fen"])
                self.assertEqual(game.headers["Result"], "0-1" if len(moves) == 4 else "*")
                if fen == black_start:
                    self.assertEqual(game.headers["SetUp"], "1")
                    self.assertIn("42... Kg8", text)

    def test_position_pgn_exports_game_prefix_and_tried_line_without_future_moves(self):
        root = chess.Board()
        root.push_san("e4")
        game = chess.pgn.read_game(io.StringIO(position_pgn(root.fen(), ["c7c5"], self.pgn)))
        self.assertEqual([move.uci() for move in game.mainline_moves()], ["e2e4", "c7c5"])
        self.assertEqual(game.headers["White"], "A")
        self.assertEqual(game.headers["Result"], "*")
        for fen, moves, pgn in (("bad", [], None), (chess.STARTING_FEN, ["e2e5"], None),
                                (root.fen(), [], "invalid"), (chess.Board().fen(), "e4", None)):
            with self.subTest(fen=fen, moves=moves, pgn=pgn), self.assertRaises(ValueError):
                position_pgn(fen, moves, pgn)
        unrelated = chess.Board()
        unrelated.push_san("d4")
        with self.assertRaisesRegex(ValueError, "does not belong"):
            position_pgn(unrelated.fen(), [], self.pgn)

    def test_study_lines_validate_variations_and_marked_moves(self):
        lines = parse_study_lines(chess.STARTING_FEN, "1. e4 e5! 2. Nf3!\n1. e4 c5 2. Nf3")
        self.assertEqual([[move["uci"] for move in line] for line in lines],
                         [["e2e4", "e7e5", "g1f3"], ["e2e4", "c7c5", "g1f3"]])
        self.assertEqual([move["marked"] for move in lines[0]], [False, True, True])
        for text in ("1. e4! e5", "1. e4 e6 2. Bh6", "1. e4 nonsense", "  "):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_study_lines(chess.STARTING_FEN, text)
        self.assertEqual(parse_study_lines(chess.STARTING_FEN, "1. e4! e5", allow_first_mark=True)[0][0]["uci"], "e2e4")

    def test_black_solution_line_marks_continuation(self):
        fen = "r7/7r/6k1/8/8/8/7P/7K b - - 0 1"
        line = parse_study_lines(fen, "1... Rxh2 2. Kxh2 Rh8!")[0]
        self.assertEqual([move["san"] for move in line], ["Rxh2+", "Kxh2", "Rh8+"])
        self.assertEqual([move["marked"] for move in line], [False, False, True])

    def test_game_replay_contains_each_position_and_move(self):
        replay = game_replay(self.pgn)
        self.assertEqual(replay["initialFen"], chess.STARTING_FEN)
        self.assertEqual([move["san"] for move in replay["moves"]],
                         ["e4", "e5", "Qh5", "Nc6", "Bc4", "Nf6", "Qxf7#"])
        board = chess.Board()
        for index, move in enumerate(replay["moves"]):
            self.assertEqual(move["ply"], index + 1)
            self.assertEqual(move["before"], board.fen())
            self.assertEqual(move["color"], "white" if board.turn else "black")
            self.assertEqual(move["uci"], board.parse_san(move["san"]).uci())
            board.push_san(move["san"])
            self.assertEqual(move["fen"], board.fen())

    def test_game_replay_custom_black_start(self):
        fen = "7k/8/8/8/8/8/P7/7K b - - 0 42"
        replay = game_replay(f'[SetUp "1"]\n[FEN "{fen}"]\n[Result "1-0"]\n\n42... Kg8 43. a4 1-0')
        self.assertEqual(replay["initialFen"], fen)
        self.assertEqual([(m["ply"], m["moveNumber"], m["color"], m["san"]) for m in replay["moves"]],
                         [(84, 42, "black", "Kg8"), (85, 43, "white", "a4")])
        self.assertEqual(replay["moves"][1]["before"], replay["moves"][0]["fen"])

    def test_game_replay_rejects_bad_games(self):
        for pgn in ("", "1. e4 e5 *", self.pgn + "\n\n" + self.pgn,
                    '[Variant "Chess960"]\n[Result "1-0"]\n\n1. e4 1-0',
                    '[SetUp "1"]\n[FEN "8/8/8/8/8/8/P7/7K w - - 0 1"]\n[Result "1-0"]\n\n1. a4 1-0',
                    '[Result "1-0"]\n\n1. e4 e5 2. Qz9 1-0'):
            with self.subTest(pgn=pgn), self.assertRaises(ValueError):
                game_replay(pgn)

    def test_explains_moves_from_mate_and_material_only(self):
        def info(board, score, *sans):
            position, line = board.copy(), []
            for san in sans:
                line.append(position.push_san(san))
            return {"pv": line, "score": chess.engine.PovScore(score, board.turn)}

        cp, mate = chess.engine.Cp, chess.engine.Mate
        board = chess.Board("4k3/8/8/3n4/8/8/3Q4/4K3 w - - 0 1")
        win = info(board, cp(900), "Qxd5", "Kf8")
        quiet = info(board, cp(500), "Kf1", "Kf8")
        self.assertEqual(explain_move(board, win["pv"][0], win, win), "Qxd5 wins a knight within 1 move.")
        self.assertEqual(explain_move(board, quiet["pv"][0], win, quiet), "Qxd5 wins a knight within 1 move.")
        close = info(board, cp(880), "Kf1", "Kf8")
        self.assertEqual(explain_move(board, close["pv"][0], win, close), "Kf1 is fine.")
        hang = info(board, cp(-600), "Qe3", "Nxe3", "Ke2")
        self.assertEqual(explain_move(board, hang["pv"][0], win, hang),
                         "After Qe3+, White loses a queen: 1. Qe3+ Nxe3.")
        mated = info(board, mate(-3), "Kf1", "Kf8")
        self.assertEqual(explain_move(board, mated["pv"][0], win, mated), "After Kf1, Black has mate in 3.")
        mating = info(board, mate(5), "Qxd5")
        self.assertEqual(explain_move(board, quiet["pv"][0], mating, quiet), "Qxd5 leads to mate in 5.")
        better = info(board, cp(900), "Qd4", "Kf8")
        self.assertEqual(explain_move(board, quiet["pv"][0], better, quiet),
                         "Kf1 costs about 4.0 pawns: White is still winning. Black's best reply is Kf8. "
                         "Best was Qd4.")
        opening = chess.Board()
        for san in ("d4", "Nf6", "c4"):
            opening.push_san(san)
        passive = info(opening, cp(-90), "a6", "Nc3")
        centre = info(opening, cp(0), "d5", "Nc3")
        self.assertEqual(explain_move(opening, passive["pv"][0], centre, passive),
                         "a6 costs about 0.9 pawns: the position goes from equal to slightly better for White. "
                         "White's best reply is Nc3. d5 was better: it attacks the pawn and takes space in the centre.")
        unfinished = chess.Board("3rk3/8/8/3n4/8/8/3Q4/4K3 w - - 0 1")
        greedy = info(unfinished, cp(100), "Qxd5")
        self.assertNotIn("wins", explain_move(unfinished, greedy["pv"][0], greedy, greedy))

    def test_ranks_only_selected_player_moves_using_same_position(self):
        depths = []

        class FakeEngine:
            id = {"name": "Test engine"}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def analyse(self, board, limit, root_moves=None):
                depths.append(limit.depth)
                best = next(iter(board.legal_moves))
                move = root_moves[0] if root_moves else best
                score = 0 if root_moves is None else -board.ply() * 20
                return {"pv": [move], "score": chess.engine.PovScore(chess.engine.Cp(score), board.turn)}

        with patch("mollychess.server.chess.engine.SimpleEngine.popen_uci", return_value=FakeEngine()):
            result = analyse_game(self.pgn, "black", "engine")
        self.assertEqual(result["engine"], "Test engine")
        self.assertEqual(set(depths), {12, 16})
        self.assertEqual(result["depth"], 16)
        self.assertEqual([item["ply"] for item in result["assessments"]], list(range(1, 8)))
        self.assertEqual([item["uci"] for item in result["assessments"]],
                         [move["uci"] for move in game_replay(self.pgn)["moves"]])
        self.assertEqual([move["ply"] for move in result["moves"]], [6])
        self.assertEqual([move["played"] for move in result["moves"]], ["Nf6"])
        self.assertEqual([move["loss"] for move in result["moves"]], [100])
        self.assertTrue(all(move["whyPlayed"] == "" and move["whyBetter"] == "" and move["takeaways"] == ""
                            for move in result["moves"]))

    def test_rechecks_every_move_before_selecting_review_positions(self):
        actual = {0: "e2e4", 1: "e7e5", 2: "d1h5", 3: "b8c6", 4: "f1c4", 5: "g8f6", 6: "h5f7"}
        calls = []

        class FakeEngine:
            id = {"name": "Test"}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def analyse(self, board, limit, root_moves=None):
                calls.append((board.ply(), limit.depth, bool(root_moves)))
                move = root_moves[0] if root_moves else next(m for m in board.legal_moves if m.uci() != actual[board.ply()])
                if board.ply() == 0:
                    score = (chess.engine.Mate(6) if not root_moves else chess.engine.Cp(1498)) if limit.depth == 12 else chess.engine.Mate(5)
                else:
                    score = chess.engine.Cp(({2: 30, 4: 0, 6: -150}.get(board.ply(), 100) if root_moves else 100))
                return {"pv": [move], "score": chess.engine.PovScore(score, board.turn)}

        with patch("mollychess.server.chess.engine.SimpleEngine.popen_uci", return_value=FakeEngine()):
            result = analyse_game(self.pgn, "white", "engine", 18)
        self.assertEqual([item["ply"] for item in result["moves"]], [7, 5])
        self.assertEqual([item["loss"] for item in result["moves"]], [250, 100])
        self.assertEqual({(ply, depth) for ply, depth, _ in calls},
                         {(ply, depth) for ply in range(7) for depth in (12, 18)})
        self.assertEqual(result["depth"], 18)

    def test_move_assessments_use_thresholds_and_preserve_mate_scores(self):
        cp, mate = chess.engine.Cp, chess.engine.Mate
        move, best = chess.Move.from_uci("e2e4"), chess.Move.from_uci("d2d4")
        for loss, label in ((0, "good"), (77, "good"), (78, "inaccuracy"), (131, "inaccuracy"),
                            (132, "mistake"), (220, "mistake"), (221, "blunder")):
            with self.subTest(loss=loss):
                self.assertEqual(move_assessment(move, best, cp(100), cp(100 - loss)), (label, loss))
        # The same pawn loss matters less when already well ahead.
        self.assertEqual(move_assessment(move, best, cp(231), cp(169)), ("good", 62))
        self.assertEqual(move_assessment(move, best, cp(900), cp(600)), ("good", 300))
        self.assertEqual(move_assessment(move, move, mate(3), mate(3)), ("best", None))
        self.assertEqual(move_assessment(move, best, cp(0), mate(-4)), ("allowed_mate", None))
        self.assertEqual(move_assessment(move, best, mate(3), cp(0)), ("missed_mate", None))
        self.assertEqual(move_assessment(move, best, mate(3), mate(5)), ("alternative", None))

    def test_review_selection_handles_mates_and_thresholds_without_fake_pawn_scores(self):
        cp, mate = chess.engine.Cp, chess.engine.Mate
        self.assertIsNone(review_candidate(cp(100), cp(23)))
        self.assertEqual(review_candidate(cp(100), cp(22)), (0, 78, "pawn_loss"))
        self.assertIsNone(review_candidate(mate(5), mate(5)))
        self.assertIsNone(review_candidate(mate(3), mate(5)))
        self.assertIsNone(review_candidate(mate(5), cp(1498)))
        self.assertIsNone(review_candidate(mate(5), cp(300)))
        self.assertEqual(review_candidate(mate(5), cp(299)), (1, None, "missed_mate"))
        self.assertEqual(review_candidate(cp(200), mate(-5)), (2, None, "allowed_mate"))
        self.assertEqual(review_candidate(mate(5), mate(-5)), (2, None, "allowed_mate"))
        self.assertIsNone(review_candidate(mate(-3), mate(-2)))

    def test_analysis_returns_no_positions_when_no_move_qualifies(self):
        class FakeEngine:
            id = {"name": "Test"}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def analyse(self, board, limit, root_moves=None):
                move = root_moves[0] if root_moves else next(iter(board.legal_moves))
                return {"pv": [move], "score": chess.engine.PovScore(chess.engine.Cp(100), board.turn)}

        with patch("mollychess.server.chess.engine.SimpleEngine.popen_uci", return_value=FakeEngine()):
            result = analyse_game(self.pgn, "black", "engine", 12)
        self.assertEqual(result["moves"], [])
        self.assertEqual(result["depth"], 12)

    def test_rejects_bad_games_and_missing_engine(self):
        for pgn in ("", "1. e4 e5 *", self.pgn + "\n\n" + self.pgn,
                    '[Result "1-0"]\n\n1. e4 e5 2. Qz9 1-0'):
            with self.subTest(pgn=pgn), self.assertRaises(ValueError):
                analyse_game(pgn, "white", "engine")
        with self.assertRaisesRegex(ValueError, "Stockfish was not found"):
            analyse_game(self.pgn, "white", None)
        with self.assertRaisesRegex(ValueError, "Choose White or Black"):
            analyse_game(self.pgn, "invalid", "engine")
        for depth in (0, 31, 1.5, True, "16", None):
            with self.subTest(depth=depth), self.assertRaisesRegex(ValueError, "Analysis depth"):
                analyse_game(self.pgn, "white", "engine", depth)

    def test_analysis_explains_fen_is_not_a_complete_game(self):
        fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        self.assertEqual(import_puzzle(fen, "start")["fen"], fen)
        with self.assertRaisesRegex(ValueError, "FEN position, not a game.*PGN.*moves and result"):
            analyse_game(fen, "white", None)
        setup_pgn = f'[SetUp "1"]\n[FEN "{fen}"]\n[Result "1-0"]\n\n1. e4 e5 1-0'
        with self.assertRaisesRegex(ValueError, "Stockfish was not found"):
            analyse_game(setup_pgn, "white", None)

    def test_exploration_validates_moves_and_preserves_history(self):
        fen = chess.STARTING_FEN
        position = exploration_position(fen, ["e2e4", "e7e5", "g1f3"])
        self.assertEqual(position["san"], "Nf3")
        self.assertEqual(position["turn"], "Black")
        self.assertIn("b8c6", position["moves"])
        for moves in (["e2e5"], ["e7e5"], ["e2e4", "e2e4"], ["bad"]):
            with self.subTest(moves=moves), self.assertRaises(ValueError):
                exploration_position(fen, moves)
        repetition = ["g1f3", "g8f6", "f3g1", "f6g8"] * 4
        self.assertEqual(exploration_position(fen, repetition)["result"], "1/2-1/2")
        with self.assertRaisesRegex(ValueError, "already ended"):
            exploration_position(fen, repetition + ["e2e4"])

    def test_exploration_handles_promotion_and_checkmate(self):
        promotion = exploration_position("7k/P7/8/8/8/8/8/7K w - - 0 1", ["a7a8n"])
        self.assertTrue(promotion["fen"].startswith("N6k/"))
        mate = exploration_position(chess.STARTING_FEN, ["f2f3", "e7e5", "g2g4", "d8h4"])
        self.assertEqual(mate["result"], "0-1")

    def test_import_puzzle_fen_and_pgn_positions(self):
        fen = "7k/P7/8/8/8/8/8/7K w - - 0 1"
        self.assertEqual(import_puzzle(fen, "start")["fen"], fen)
        pgn = '[SetUp "1"]\n[FEN "7k/P7/8/8/8/8/8/7K w - - 0 1"]\n\n1. a8=Q+ Kh7 *'
        self.assertEqual(import_puzzle(pgn, "start")["fen"], fen)
        final = import_puzzle(pgn, "end")
        self.assertTrue(final["fen"].startswith("Q7/7k/"))
        self.assertEqual(final["turn"], "White")
        self.assertEqual(import_puzzle("1. e4 e5 *", "end")["fen"],
                         exploration_position(chess.STARTING_FEN, ["e2e4", "e7e5"])["fen"])

    def test_import_puzzle_rejects_bad_input_and_multiple_games(self):
        for text in ("", "not a position", "8/8/8/8/8/8/8/8 w - - 0 1",
                     "1. e4 Qz9 *", "1. e4 *\n\n1. d4 *",
                     '[Variant "Chess960"]\n\n*'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                import_puzzle(text, "start")
        with self.assertRaises(ValueError):
            import_puzzle(chess.STARTING_FEN, "middle")

    def test_import_puzzle_with_result_on_fen_header_line(self):
        fen = "3rrk2/R4ppB/7p/1p2N1q1/nPbP1p2/2PQ1P2/6PP/4R1K1 w - - 0 1"
        for result in ("*", "1-0"):
            pgn = f'[SetUp "1"]\n[FEN "{fen}"] {result}'
            with self.subTest(result=result):
                position = import_puzzle(pgn, "start")
                self.assertEqual(position["fen"], fen)
                self.assertEqual(position["turn"], "White")
        with self.assertRaises(ValueError):
            import_puzzle(f'[SetUp "1"]\n[FEN "{fen}"] junk', "start")

    def test_game_continuation_matches_saved_position(self):
        board = chess.Board()
        board.push_san("e4")
        board.push_san("e5")
        continuation = game_continuation(self.pgn, 3, board.fen())
        self.assertEqual(continuation["moves"][:3], ["d1h5", "b8c6", "f1c4"])
        self.assertEqual(continuation["line"], "2. Qh5 Nc6 3. Bc4 Nf6 4. Qxf7#")
        board.push_san("Qh5")
        self.assertTrue(game_continuation(self.pgn, 4, board.fen())["line"].startswith("2...Nc6"))
        with self.assertRaisesRegex(ValueError, "does not match"):
            game_continuation(self.pgn, 3, chess.STARTING_FEN)
        with self.assertRaisesRegex(ValueError, "does not identify"):
            game_continuation(self.pgn, None, chess.STARTING_FEN)

    def test_played_move_is_evaluated_at_the_same_depth_or_reused(self):
        class FakeAnalysis:
            def __init__(self, info):
                self.info = info

            def __enter__(self):
                return iter(self.info)

            def __exit__(self, *args):
                pass

        class FakeEngine:
            def __init__(self):
                self.calls = []
                self.after_fens = []
                self.empty_after = False

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def analysis(self, board, limit, multipv=None, root_moves=None):
                self.calls.append((limit.depth, multipv, root_moves))
                if root_moves:
                    return FakeAnalysis([{"depth": limit.depth, "pv": root_moves,
                                          "score": chess.engine.PovScore(chess.engine.Cp(-50), chess.WHITE)}])
                if multipv is None:
                    self.after_fens.append(board.fen())
                    if self.empty_after:
                        return FakeAnalysis([])
                    return FakeAnalysis([{"depth": limit.depth,
                                          "score": chess.engine.PovScore(chess.engine.Cp(-35), chess.WHITE)}])
                return FakeAnalysis([
                    {"depth": limit.depth, "multipv": 1, "pv": [chess.Move.from_uci("e2e4")],
                     "score": chess.engine.PovScore(chess.engine.Cp(100), chess.WHITE)},
                    {"depth": limit.depth, "multipv": 2, "pv": [chess.Move.from_uci("d2d4")],
                     "score": chess.engine.PovScore(chess.engine.Cp(30), chess.WHITE)},
                ])

            def quit(self):
                pass

        class FakeHandler:
            def __init__(self):
                self.wfile = io.BytesIO()

            def send_response(self, status):
                self.status = status

            def send_header(self, *args):
                pass

            def end_headers(self):
                pass

        engine, handler = FakeEngine(), FakeHandler()
        with patch("mollychess.server.chess.engine.SimpleEngine.popen_uci", return_value=engine):
            stream_position(handler, chess.STARTING_FEN, [], "engine", 18, "Nf3")
        records = [json.loads(line) for line in handler.wfile.getvalue().splitlines()]
        self.assertEqual(engine.calls, [(18, 3, None), (18, None, [chess.Move.from_uci("g1f3")]), (18, None, None)])
        self.assertEqual([(item.get("type"), item.get("cp")) for item in records],
                         [(None, 100), (None, 30), ("phase", None), ("played", -50),
                          ("phase", None), ("after", -35), (None, None)])
        self.assertEqual((records[3]["line"], records[3]["moves"]), ("1. Nf3", ["g1f3"]))
        self.assertEqual(engine.after_fens, [exploration_position(chess.STARTING_FEN, ["g1f3"])["fen"]])

        engine, handler = FakeEngine(), FakeHandler()
        with patch("mollychess.server.chess.engine.SimpleEngine.popen_uci", return_value=engine):
            stream_position(handler, chess.STARTING_FEN, [], "engine", 18, "d4")
        records = [json.loads(line) for line in handler.wfile.getvalue().splitlines()]
        self.assertEqual(len(engine.calls), 2)
        self.assertEqual([(item["depth"], item["cp"]) for item in records if item.get("type") == "played"], [(18, 30)])
        self.assertEqual([(item["depth"], item["cp"]) for item in records if item.get("type") == "after"], [(18, -35)])
        engine, handler = FakeEngine(), FakeHandler()
        engine.empty_after = True
        with patch("mollychess.server.chess.engine.SimpleEngine.popen_uci", return_value=engine):
            stream_position(handler, chess.STARTING_FEN, [], "engine", 18, "d4")
        records = [json.loads(line) for line in handler.wfile.getvalue().splitlines()]
        self.assertIn("No evaluation was returned for the position after your move", records[-1]["error"])
        self.assertFalse(any(item.get("complete") for item in records))
        for invalid in ("--", "e5", 42):
            with self.subTest(played=invalid), self.assertRaisesRegex(ValueError, "saved move"):
                stream_position(FakeHandler(), chess.STARTING_FEN, [], "engine", 16, invalid)
        self.assertEqual(score_details(chess.engine.MateGiven)["mateWinner"], "white")
        self.assertEqual(score_details(chess.engine.Mate(0))["mateWinner"], "black")

    def test_terminal_position_after_played_move_has_exact_score(self):
        class FakeEngine:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def analysis(self, board, limit, multipv=None, root_moves=None):
                move = next(iter(board.legal_moves))
                info = {"depth": limit.depth, "pv": [move],
                        "score": chess.engine.PovScore(chess.engine.Cp(0), chess.WHITE)}
                if root_moves:
                    info["pv"] = root_moves
                return self.Analysis([info])

            class Analysis:
                def __init__(self, info):
                    self.info = info

                def __enter__(self):
                    return iter(self.info)

                def __exit__(self, *args):
                    pass

            def quit(self):
                pass

        class FakeHandler:
            def __init__(self):
                self.wfile = io.BytesIO()

            def send_response(self, status):
                pass

            def send_header(self, *args):
                pass

            def end_headers(self):
                pass

        board = chess.Board()
        for san in ("f3", "e5", "g4"):
            board.push_san(san)
        examples = [
            (board.fen(), "Qh4#", None, 0, "black"),
            ("7k/8/5KQ1/8/8/8/8/8 w - - 0 1", "Qg7#", None, 0, "white"),
            ("7k/8/5KQ1/8/8/8/8/8 w - - 0 1", "Qf7", 0, None, None),
        ]
        for fen, played, cp, mate, winner in examples:
            with self.subTest(played=played):
                engine, handler = FakeEngine(), FakeHandler()
                with patch("mollychess.server.chess.engine.SimpleEngine.popen_uci", return_value=engine):
                    stream_position(handler, fen, [], "engine", 12, played)
                records = [json.loads(line) for line in handler.wfile.getvalue().splitlines()]
                after = next(item for item in records if item.get("type") == "after")
                self.assertEqual((after["depth"], after["cp"], after["mate"], after["mateWinner"]),
                                 (12, cp, mate, winner))
                self.assertTrue(records[-1]["complete"])

    def test_streams_engine_lines_and_releases_engine_on_disconnect(self):
        class FakeAnalysis:
            def __enter__(self):
                return iter([
                    {"depth": 9, "multipv": 1, "pv": [chess.Move.from_uci("e2e4")],
                     "score": chess.engine.PovScore(chess.engine.Cp(42), chess.WHITE)},
                ])

            def __exit__(self, *args):
                pass

        class FakeEngine:
            closed = False

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.closed = True

            def analysis(self, board, limit, multipv):
                self.multipv = multipv
                self.depth = limit.depth
                return FakeAnalysis()

            def quit(self):
                self.quit_called = True

        class FakeHandler:
            close_connection = False

            def __init__(self, output):
                self.wfile = output

            def send_response(self, status):
                self.status = status

            def send_header(self, *args):
                pass

            def end_headers(self):
                pass

        engine = FakeEngine()
        handler = FakeHandler(io.BytesIO())
        with patch("mollychess.server.chess.engine.SimpleEngine.popen_uci", return_value=engine):
            stream_position(handler, chess.STARTING_FEN, [], "engine")
        line, complete = [json.loads(item) for item in handler.wfile.getvalue().splitlines()]
        self.assertEqual((handler.status, engine.multipv, line["move"], line["cp"]), (200, 3, "e2e4", 42))
        self.assertEqual((engine.depth, line["description"], complete), (16, "Pawn from e2 to e4", {"complete": True, "depth": 9}))
        self.assertTrue(engine.closed)
        self.assertTrue(engine.quit_called)

        engine = FakeEngine()
        with patch("mollychess.server.chess.engine.SimpleEngine.popen_uci", return_value=engine):
            stream_position(FakeHandler(io.BytesIO()), chess.STARTING_FEN, [], "engine", 21)
        self.assertEqual(engine.depth, 21)
        for invalid in (0, 31, 1.5, True, "16", None):
            with self.subTest(depth=invalid), self.assertRaisesRegex(ValueError, "Explorer depth"):
                stream_position(FakeHandler(io.BytesIO()), chess.STARTING_FEN, [], "engine", invalid)

        class Disconnected(io.BytesIO):
            def write(self, data):
                raise BrokenPipeError()

        engine = FakeEngine()
        with patch("mollychess.server.chess.engine.SimpleEngine.popen_uci", return_value=engine):
            stream_position(FakeHandler(Disconnected()), chess.STARTING_FEN, [], "engine")
        self.assertTrue(engine.closed)
        self.assertTrue(engine.quit_called)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        Handler.data_path = Path(self.tmp.name) / "records.json"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.state_lock = threading.Lock()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.tmp.cleanup()

    def post(self, path, body, origin=None, revision="empty"):
        req = urllib.request.Request(
            self.base + path, data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "X-Tracker-Request": "1",
                     "X-Tracker-Revision": revision, "Origin": origin or self.base})
        return urllib.request.urlopen(req)

    def test_serves_branding_assets(self):
        for path, content_type in (("/molly-logo.webp", "image/webp"), ("/favicon.ico", "image/x-icon")):
            with self.subTest(path=path), urllib.request.urlopen(self.base + path) as response:
                self.assertEqual(response.headers.get_content_type(), content_type)
                self.assertGreater(len(response.read()), 0)

    def test_game_replay_endpoint_reports_results_and_errors(self):
        with self.post("/api/game-replay", {"pgn": "1. e4 e5 1-0"}) as response:
            self.assertEqual([move["san"] for move in json.load(response)["moves"]], ["e4", "e5"])
        with self.assertRaises(urllib.error.HTTPError) as rejected:
            self.post("/api/game-replay", {"pgn": "1. e4 *"})
        self.assertEqual(rejected.exception.code, 400)
        self.assertIn("completed", json.load(rejected.exception)["error"])

    def test_journal_markdown_renders_without_html_or_remote_images(self):
        text = "## Plans\n\n- **Keep** a file\n  - nested\n\n<script>alert(1)</script> [bad](javascript:alert%281%29) ![image](https://example.com/image.png)"
        with self.post("/api/render-markdown", {"text": text}) as response:
            rendered = json.load(response)["html"]
        self.assertIn("<h2>Plans</h2>", rendered)
        self.assertIn("<strong>Keep</strong>", rendered)
        self.assertEqual(rendered.count("<ul>"), 2)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertNotIn("<script>", rendered)
        self.assertNotIn("<img", rendered)
        self.assertNotIn('href="javascript:', rendered)
        with self.assertRaises(urllib.error.HTTPError) as rejected:
            self.post("/api/render-markdown", {"text": 1})
        self.assertEqual(rejected.exception.code, 400)

    def test_journal_markdown_renders_tables_safely(self):
        text = "| Cons | Pros |\n| --- | --- |\n| **Less** flexibility | Open files |\n| <script>bad()</script> | ![image](https://example.com/image.png) |"
        with self.post("/api/render-markdown", {"text": text}) as response:
            rendered = json.load(response)["html"]
        self.assertIn("<th>Cons</th>", rendered)
        self.assertIn("<th>Pros</th>", rendered)
        self.assertIn("<td><strong>Less</strong> flexibility</td>", rendered)
        self.assertIn("<td>Open files</td>", rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertNotIn("<script>", rendered)
        self.assertNotIn("<img", rendered)

    def test_save_reload_and_conflicting_updates(self):
        with urllib.request.urlopen(self.base + "/api/data") as response:
            initial = json.load(response)
        self.assertEqual(initial, {"data": None, "revision": "empty"})
        with self.post("/api/data", {"version": 1, "value": "first"}) as response:
            revision = json.load(response)["revision"]
        with self.assertRaises(urllib.error.HTTPError) as conflict:
            self.post("/api/data", {"version": 1, "value": "stale"})
        self.assertEqual(conflict.exception.code, 409)
        with self.post("/api/data", {"version": 2, "value": "updated"}, revision=revision):
            pass
        with urllib.request.urlopen(self.base + "/api/data") as response:
            self.assertEqual(json.load(response)["data"]["value"], "updated")

    def test_cross_origin_write_and_unknown_host_are_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as rejected:
            self.post("/api/data", {"version": 1}, origin="https://example.com")
        self.assertEqual(rejected.exception.code, 403)
        req = urllib.request.Request(self.base + "/api/data", headers={"Host": "example.com"})
        with self.assertRaises(urllib.error.HTTPError) as rejected:
            urllib.request.urlopen(req)
        self.assertEqual(rejected.exception.code, 400)


class DataMigrationTests(unittest.TestCase):
    def test_copies_legacy_records_once_without_overwriting(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            legacy = home / ".woodpecker-tracker" / "tracker.json"
            legacy.parent.mkdir()
            legacy.write_bytes(b'{"version":2,"original":true}')
            target, migrated = default_data_path(home)
            self.assertTrue(migrated)
            self.assertEqual(target, home / ".mollychess" / "tracker.json")
            self.assertEqual(target.read_bytes(), legacy.read_bytes())
            target.write_bytes(b'{"version":2,"new":true}')
            self.assertEqual(default_data_path(home), (target, False))
            self.assertEqual(target.read_bytes(), b'{"version":2,"new":true}')
            self.assertEqual(legacy.read_bytes(), b'{"version":2,"original":true}')

    def test_fresh_install_does_not_create_records(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            target, migrated = default_data_path(home)
            self.assertEqual(target, home / ".mollychess" / "tracker.json")
            self.assertFalse(migrated)
            self.assertFalse(target.exists())

    def test_concurrent_migration_does_not_overwrite_winner(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            legacy = home / ".woodpecker-tracker" / "tracker.json"
            legacy.parent.mkdir()
            legacy.write_bytes(b"old records")
            target = home / ".mollychess" / "tracker.json"

            def publish_first(temporary, destination):
                target.write_bytes(b"new records")
                raise FileExistsError(destination)

            with patch("mollychess.server.os.link", side_effect=publish_first):
                self.assertEqual(default_data_path(home), (target, False))
            self.assertEqual(target.read_bytes(), b"new records")
            self.assertEqual(list(target.parent.iterdir()), [target])

    def test_custom_data_directory_does_not_trigger_default_migration(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("sys.argv", ["mollychess", "--data-dir", directory]), \
                 patch("mollychess.server.default_data_path") as migrate, \
                 patch("mollychess.server.ThreadingHTTPServer") as server, \
                 patch.object(Handler, "data_path"), patch.object(Handler, "engine_path"), \
                 patch("sys.stdout", new_callable=io.StringIO):
                server.return_value.serve_forever.side_effect = KeyboardInterrupt
                self.assertEqual(main(), 0)
                self.assertEqual(Handler.data_path, Path(directory).resolve() / "tracker.json")
                migrate.assert_not_called()

    def test_migration_error_does_not_create_partial_records(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            legacy = home / ".woodpecker-tracker" / "tracker.json"
            legacy.parent.mkdir()
            legacy.write_bytes(b"records")
            with patch("mollychess.server.os.link", side_effect=OSError("cannot publish")):
                with self.assertRaisesRegex(OSError, "cannot publish"):
                    default_data_path(home)
            self.assertEqual(legacy.read_bytes(), b"records")
            self.assertEqual(list((home / ".mollychess").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
