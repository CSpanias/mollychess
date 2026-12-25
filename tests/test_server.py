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
from openpyxl import load_workbook

from mollychess.server import Handler, analyse_game, default_data_path, exploration_position, export_workbook, game_continuation, game_replay, import_puzzle, main, review_candidate, score_details, stream_position


class AnalysisTests(unittest.TestCase):
    pgn = '[White "A"]\n[Black "B"]\n[Result "1-0"]\n\n1. e4 e5 2. Qh5 Nc6 3. Bc4 Nf6 4. Qxf7# 1-0'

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
                score = 0 if root_moves is None else -board.ply() * 10
                return {"pv": [move], "score": chess.engine.PovScore(chess.engine.Cp(score), board.turn)}

        with patch("mollychess.server.chess.engine.SimpleEngine.popen_uci", return_value=FakeEngine()):
            result = analyse_game(self.pgn, "black", "engine")
        self.assertEqual(result["engine"], "Test engine")
        self.assertEqual(set(depths), {12, 16})
        self.assertEqual(result["depth"], 16)
        self.assertEqual([move["ply"] for move in result["moves"]], [6])
        self.assertEqual([move["played"] for move in result["moves"]], ["Nf6"])
        self.assertEqual([move["loss"] for move in result["moves"]], [50])
        self.assertTrue(all(move["whyPlayed"] == "" and move["whyBetter"] == "" and move["takeaways"] == ""
                            for move in result["moves"]))

    def test_rechecks_every_move_before_selecting_review_positions(self):
        actual = {0: "e2e4", 2: "d1h5", 4: "f1c4", 6: "h5f7"}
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
                    score = chess.engine.Cp(({2: 51, 4: 50, 6: -150}[board.ply()] if root_moves else 100))
                return {"pv": [move], "score": chess.engine.PovScore(score, board.turn)}

        with patch("mollychess.server.chess.engine.SimpleEngine.popen_uci", return_value=FakeEngine()):
            result = analyse_game(self.pgn, "white", "engine", 18)
        self.assertEqual([item["ply"] for item in result["moves"]], [7, 5])
        self.assertEqual([item["loss"] for item in result["moves"]], [250, 50])
        self.assertEqual({(ply, depth) for ply, depth, _ in calls},
                         {(ply, depth) for ply in (0, 2, 4, 6) for depth in (12, 18)})
        self.assertEqual(result["depth"], 18)

    def test_review_selection_handles_mates_and_thresholds_without_fake_pawn_scores(self):
        cp, mate = chess.engine.Cp, chess.engine.Mate
        self.assertIsNone(review_candidate(cp(100), cp(51)))
        self.assertEqual(review_candidate(cp(100), cp(50)), (0, 50, "pawn_loss"))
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


class ExportTests(unittest.TestCase):
    def test_export_shared_motifs_with_legacy_fallback_and_preserved_notes(self):
        data = {"version": 2, "sets": [
            {"id": "set", "name": "Set", "cycles": [], "motifs": {"2": ["Fork", "M3"], "3": []},
             "exercises": [
                 {"cycle": 2, "position": 1, "note": "Later"},
                 {"cycle": 1, "position": 1, "note": "Pin", "score": 0},
                 {"cycle": 2, "position": 2, "note": "Kept", "score": 1},
                 {"cycle": 1, "position": 3, "note": "Old", "score": 0},
             ]},
        ], "profiles": {}}
        workbook = load_workbook(io.BytesIO(export_workbook(data)), data_only=False)
        sheet = workbook["Exercises"]
        self.assertEqual(sheet["J1"].value, "Motifs (JSON array)")
        self.assertEqual(json.loads(sheet["J2"].value), ["Pin"])
        self.assertEqual(json.loads(sheet["J3"].value), ["Pin"])
        self.assertEqual(json.loads(sheet["J4"].value), ["Fork", "M3"])
        self.assertEqual(json.loads(sheet["J5"].value), [])
        self.assertEqual(sheet["G4"].value, "Kept")
        self.assertEqual(sheet["J4"].data_type, "s")

    def test_export_preserves_records_and_treats_notes_as_text(self):
        data = {
            "version": 1,
            "cycles": [{"cycle": 1, "targetDays": 28, "start": "2026-12-07", "finish": ""}],
            "exercises": [{"cycle": 1, "position": 1, "date": "2026-12-07",
                           "seconds": 43, "score": 0, "maximum": 2, "note": "=1+1"}],
            "profiles": {"example": {"games": [{"date": "2026-12-06", "result": "Win",
                        "rating": 1100, "url": "https://www.chess.com/game/1"}],
                        "ratings": [{"date": "2026-12-06", "rating": 1108}]}},
        }
        workbook = load_workbook(io.BytesIO(export_workbook(data)), data_only=False)
        self.assertEqual(workbook.sheetnames, ["Recorded exercises", "Cycles", "Exercises", "Rapid games", "Rapid ratings"])
        self.assertEqual(workbook["Exercises"]["D2"].value, 43)
        self.assertEqual(workbook["Exercises"]["E2"].value, 0)
        self.assertEqual(workbook["Exercises"]["G2"].value, "=1+1")
        self.assertEqual(workbook["Exercises"]["G2"].data_type, "s")
        self.assertEqual(workbook["Rapid ratings"]["C2"].value, 1108)
        self.assertEqual(workbook["Exercises"]["H2"].value, "original")

    def test_recorded_exercises_first_sheet_excludes_plans_and_keeps_zeroes(self):
        data = {"version": 2, "sets": [
            {"id": "empty", "name": "Easy", "cycles": [],
             "exercises": [{"cycle": 1, "position": 1, "date": "2026-12-07"}]},
            {"id": "active", "name": "Easy", "cycles": [],
             "exercises": [
                 {"cycle": 1, "position": 1, "date": "2026-12-06", "seconds": 0, "score": 0},
                 {"cycle": 1, "position": 2, "note": "=note"},
                 {"cycle": 1, "position": 3, "maximum": 2},
                 {"cycle": 1, "position": 4, "date": "2026-12-07", "note": ""},
             ]},
        ], "profiles": {}}
        workbook = load_workbook(io.BytesIO(export_workbook(data)), data_only=False)
        sheet = workbook["Recorded exercises"]
        self.assertEqual(sheet.max_row, 4)
        self.assertEqual([sheet.cell(row, 2).value for row in range(2, 5)], [1, 2, 3])
        self.assertEqual(sheet["D2"].value, 0)
        self.assertEqual(sheet["E2"].value, 0)
        self.assertEqual(sheet["H2"].value, "active")
        self.assertEqual(sheet["G3"].data_type, "s")
        self.assertEqual(workbook["Exercises"].max_row, 6)

    def test_export_keeps_sets_separate_and_preserves_book_numbers(self):
        data = {"version": 2, "sets": [
            {"id": "one", "name": "Easy", "cycles": [{"cycle": 1}],
             "exercises": [{"cycle": 1, "position": 1, "score": 0, "note": "old"}]},
            {"id": "two", "name": "=custom", "cycles": [{"cycle": 1}],
             "exercises": [{"cycle": 1, "position": 400, "seconds": 43, "note": "new"}]},
        ], "profiles": {}}
        workbook = load_workbook(io.BytesIO(export_workbook(data)), data_only=False)
        self.assertEqual(workbook["Cycles"]["E3"].value, "two")
        self.assertEqual(workbook["Exercises"]["B3"].value, 400)
        self.assertEqual(workbook["Exercises"]["D3"].value, 43)
        self.assertEqual(workbook["Exercises"]["H3"].value, "two")
        self.assertEqual(workbook["Exercises"]["I3"].value, "=custom")
        self.assertEqual(workbook["Exercises"]["I3"].data_type, "s")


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
