import copy
import io
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

import chess
import chess.pgn
try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

from mollychess.server import Handler, game_replay, read_data, write_json


def training_set(identifier, start, scored=False):
    return {
        "id": identifier, "name": "Easy", "first": 1, "last": 1,
        "cycles": [
            {"cycle": n, "start": start if n == 1 else "", "finish": "",
             "targetDays": 28 if n == 1 else None}
            for n in range(1, 8)
        ],
        "exercises": [
            {"cycle": n, "position": 1, "date": start if n == 1 else "",
             "seconds": 43 if scored and n == 1 else None,
             "score": 0 if scored and n == 1 else None,
             "maximum": 2 if scored and n == 1 else None, "note": ""}
            for n in range(1, 8)
        ],
    }


def game_review(identifier, white):
    return {
        "id": identifier, "pgn": "1. e4 e5 1-0", "color": "white",
        "white": white, "black": "B", "result": "1-0", "engine": "Test", "depth": 12,
        "moves": [{"ply": 1, "fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
                   "moveNumber": 1, "played": "e4", "best": "d4", "line": "1. d4",
                   "whyPlayed": "Saved note", "whyBetter": "", "takeaways": ""}],
    }


def game_assessments(pgn):
    return [{"ply": move["ply"], "fen": move["before"], "uci": move["uci"],
             "played": move["san"], "best": move["san"], "line": move["san"],
             "rating": "best", "loss": 0, "bestEvaluation": "+20", "playedEvaluation": "+20"}
            for move in game_replay(pgn)["moves"]]


@unittest.skipUnless(sync_playwright, "Playwright is required for browser tests")
class TrackerBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        Handler.data_path = Path(self.tmp.name) / "records.json"
        self.data = {
            "version": 2,
            "sets": [training_set("empty", "2026-12-07"),
                     training_set("recorded", "2026-12-06", scored=True)],
            "activeSetId": "empty",
            "profiles": {"example": {"games": [], "ratings": [{"date": "2026-12-06", "rating": 1108}]}},
            "activeUser": "example",
        }
        write_json(Handler.data_path, self.data)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.state_lock = threading.Lock()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.page = self.browser.new_page(timezone_id="UTC")
        self.page.goto(f"http://127.0.0.1:{self.server.server_port}/")
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#tracker-workspace-button").click()

    def tearDown(self):
        self.page.close()
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.tmp.cleanup()

    def saved_data(self):
        return read_data(Handler.data_path)[0]

    def show_engine_results(self):
        """Reveal saved engine output without starting a live search."""
        self.page.wait_for_selector("#game-replay-moves, #game-replay .error-text", state="attached")
        self.page.evaluate("document.querySelector('#game-replay').classList.remove('engine-off')")

    def open_study(self):
        self.show_engine_results()
        self.page.locator('#game-replay [data-open-study="0"]').first.click()

    def open_games(self):
        if not self.page.locator("#analysis-menu").evaluate("(menu) => menu.open"):
            self.page.locator("#analysis-menu > summary").click()

    def opening_action(self, action):
        if self.page.locator("#opening-board-section").is_visible():
            self.page.locator("#opening-board-close").click()
        if self.page.locator("#opening-view").is_hidden():
            self.page.locator('#opening-list [data-opening-action="open-opening"]').first.click()
        button = self.page.locator(f'[data-opening-action="{action}"]')
        button.locator("xpath=ancestor::details").locator("summary").click()
        button.click()

    def test_opening_board_is_centred_when_opened(self):
        self.data["openings"] = [{"id": "colle", "name": "Colle", "color": "white", "lines": [
            {"id": "main", "name": "Main", "text": "d4", "notes": "",
             "moves": [{"uci": "d2d4", "san": "d4", "marked": False}]}]}]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#openings-workspace-button").click()
        for height in (768, 500):
            self.page.set_viewport_size({"width": 1460, "height": height})
            self.opening_action("study")
            self.page.wait_for_function("""() => {
                const box = document.querySelector('#opening-board').getBoundingClientRect();
                return box.top >= 0 && box.bottom <= innerHeight &&
                    Math.abs(box.top - (innerHeight - box.bottom)) <= 4;
            }""")

    def select_review(self, value):
        self.open_games()
        self.page.locator("#analysis-select").select_option(value)

    def confirm(self, accept):
        messages = []

        def handle(dialog):
            messages.append(dialog.message)
            dialog.accept() if accept else dialog.dismiss()

        if not self.page.locator("#setup").is_visible():
            self.page.locator('[data-tab="setup"]').click()
        self.page.once("dialog", handle)
        self.page.locator("#delete-set").click()
        return messages

    def test_puzzle_import_board_timer_and_shared_cycles(self):
        self.page.set_viewport_size({"width": 1365, "height": 900})
        self.page.locator('[aria-label="Exercise 1 result"]').select_option("1")
        self.page.locator(".open-puzzle").click()
        self.assertEqual(self.page.locator("#puzzle-dialog").bounding_box()["width"], 680)
        self.page.locator("#puzzle-text").fill(
            '[SetUp "1"]\n[FEN "7k/P7/8/8/8/8/8/7K w - - 0 1"]\n\n*')
        self.page.locator("#puzzle-import-form button").click()
        self.page.get_by_text("Position saved. Check the board and side to move.").wait_for()
        self.assertTrue(self.page.locator("#puzzle-timer").is_visible())
        self.assertEqual(self.page.locator('[aria-label="Exercise 1 result"]').input_value(), "1")
        self.assertEqual(self.saved_data()["sets"][0]["puzzles"]["1"],
                         "7k/P7/8/8/8/8/8/7K w - - 0 1")
        self.assertEqual(self.page.locator("#puzzle-turn").inner_text(), "White to move")
        self.assertTrue(self.page.locator("#puzzle-dialog").evaluate("(dialog) => dialog.open"))
        bounds = self.page.locator("#puzzle-dialog").bounding_box()
        self.assertEqual(bounds["width"], 1200)
        self.assertGreater(bounds["x"], 0)
        self.assertGreater(bounds["y"], 0)
        self.page.locator("#puzzle-close").click()
        self.page.locator(".open-puzzle").click()
        self.assertTrue(self.page.locator("#puzzle-import").is_hidden())
        self.page.locator("#puzzle-timer").click()
        self.assertEqual(self.page.locator(".timer-button").inner_text(), "Stop")
        self.assertIn("left", self.page.locator("#puzzle-remaining").inner_text())
        self.page.once("dialog", lambda dialog: dialog.accept("n"))
        self.page.locator('#puzzle-board [data-square="a7"]').click()
        self.page.locator('#puzzle-board [data-square="a8"]').click()
        self.page.get_by_text("Moves: 1. a8=N").wait_for()
        self.assertEqual(self.page.locator("#puzzle-timer").inner_text(), "Start")
        self.assertIn("Game over:", self.page.locator("#puzzle-turn").inner_text())
        self.page.locator('[data-puzzle-action="back"]').click()
        self.page.wait_for_function("document.querySelector('#puzzle-history').textContent === ''")
        self.assertTrue(self.page.locator("#puzzle-history").is_hidden())
        self.page.locator("#puzzle-close").click()
        self.page.locator("#save-exercises").click()
        self.page.get_by_text("Exercises saved locally.", exact=False).wait_for()
        self.page.locator(".timer-button").click()
        self.assertTrue(self.page.locator("#puzzle-panel").is_visible())
        self.assertEqual(self.page.locator("#puzzle-timer").inner_text(), "Stop")
        self.page.locator("#puzzle-timer").click()
        self.page.locator("#puzzle-close").click()
        self.page.locator("#save-exercises").click()
        self.page.wait_for_function("document.querySelector('#puzzle-panel').hidden")
        self.page.locator("#cycle-select").select_option("2")
        self.page.locator(".open-puzzle").click()
        self.page.get_by_text("White to move", exact=True).wait_for()
        self.assertEqual(self.page.locator('#puzzle-board [data-square="a7"]').get_attribute("aria-label"), "a7 white pawn")
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.assertEqual(self.saved_data()["sets"][0]["puzzles"]["1"],
                         "7k/P7/8/8/8/8/8/7K w - - 0 1")

    def test_save_puzzle_result_keeps_current_puzzle_open(self):
        training = self.data["sets"][0]
        training["last"] = 2
        training["puzzles"] = {"1": chess.STARTING_FEN, "2": chess.STARTING_FEN}
        training["exercises"].extend({**exercise, "position": 2} for exercise in list(training["exercises"]))
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator('[aria-label="Exercise 1 solve seconds"]').fill("23")
        self.page.locator('[aria-label="Open puzzle 1"]').click()
        self.page.locator("#puzzle-board button").first.wait_for()
        self.page.locator("#puzzle-save").click()
        self.assertIn("Choose Solved or Not solved", self.page.locator("#puzzle-notice").inner_text())
        self.page.locator("#puzzle-result").select_option("1")
        self.page.route("**/api/data", lambda route: route.fulfill(status=500, json={"error": "Storage unavailable"}), times=1)
        self.page.locator("#puzzle-save").click()
        self.page.get_by_text("Storage unavailable", exact=True).wait_for()
        self.assertIsNone(self.saved_data()["sets"][0]["exercises"][0]["score"])
        self.assertEqual(self.page.locator("#puzzle-result").input_value(), "1")
        self.page.locator("#puzzle-save").click()
        self.page.get_by_text("Exercise saved.", exact=True).wait_for()
        self.assertTrue(self.page.locator("#puzzle-dialog").evaluate("(el) => el.open"))
        self.assertEqual(self.page.locator("#puzzle-title").inner_text(), "Exercise 1")
        item = self.saved_data()["sets"][0]["exercises"][0]
        self.assertEqual((item["score"], item["seconds"]), (1, 23))
        self.assertEqual(item["date"], self.page.evaluate("new Date().toISOString().slice(0, 10)"))
        self.assertEqual(self.page.locator('[aria-label="Exercise 1 result"]').input_value(), "1")
        self.assertIn("1 of 2 saved", self.page.locator("#puzzle-session-progress").inner_text())
        self.page.locator("#puzzle-close").click()
        self.assertFalse(self.page.locator("#puzzle-dialog").evaluate("(el) => el.open"))
        self.page.locator('[aria-label="Open puzzle 1"]').click()
        self.page.locator("#puzzle-board button").first.wait_for()
        self.page.locator("#puzzle-save-next").click()
        self.page.locator("#puzzle-title").get_by_text("Exercise 2", exact=True).wait_for()

    def test_focused_session_scores_saved_lines_and_saves_before_next(self):
        start = chess.STARTING_FEN
        training = self.data["sets"][0]
        training["last"] = 2
        training["puzzles"] = {"1": start, "2": start}
        training["exercises"].extend({**exercise, "position": 2} for exercise in list(training["exercises"]))
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator(".edit-puzzle").first.click()
        self.page.locator("#puzzle-board button").first.wait_for()
        self.page.locator("#puzzle-lines").fill("1. e4 e5 2. Nf3\n1. e4 c5 2. Nf3")
        self.page.locator("#puzzle-solutions-form button").click()
        self.page.get_by_text("Solution saved for all cycles.").wait_for()
        self.assertTrue(self.page.locator("#puzzle-session").is_hidden())
        self.page.locator("#puzzle-close").click()
        self.page.locator("#home-workspace-button").click()
        self.page.locator('[data-open-workspace="tracker"]').click()
        self.page.locator(".open-puzzle").first.click()
        self.page.locator("#puzzle-board button").first.wait_for()
        self.assertTrue(self.page.locator("#puzzle-solutions").is_hidden())
        for expected, source, target in (("", "e2", "e4"), ("", "e7", "e5"), ("1", "g1", "f3")):
            self.page.locator(f'#puzzle-board [data-square="{source}"]').click()
            self.page.locator(f'#puzzle-board [data-square="{target}"]').click()
            self.page.wait_for_function(
                "(target) => document.querySelector('#puzzle-history').textContent.includes(target)",
                arg={"e4": "e4", "e5": "e5", "f3": "Nf3"}[target])
            self.assertEqual(self.page.locator("#puzzle-result").input_value(), expected)
        self.page.locator("#puzzle-save-next").click()
        self.page.locator("#puzzle-title").get_by_text("Exercise 2", exact=True).wait_for()
        self.assertEqual(self.saved_data()["sets"][0]["exercises"][0]["score"], 1)
        self.assertEqual(self.saved_data()["sets"][0]["exercises"][0]["maximum"], 1)
        self.assertEqual(len(self.saved_data()["sets"][0]["solutions"]["1"]["lines"]), 2)
        self.page.locator("#puzzle-close").click()
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")

    def test_save_next_identifies_other_unsaved_exercises(self):
        training = self.data["sets"][0]
        training["last"] = 3
        training["puzzles"] = {str(number): chess.STARTING_FEN for number in range(1, 4)}
        original = list(training["exercises"])
        training["exercises"].extend(
            {**exercise, "position": position}
            for position in (2, 3) for exercise in original
        )
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator('[aria-label="Exercise 2 solve seconds"]').fill("12")
        self.page.locator('[aria-label="Exercise 3 solve seconds"]').fill("15")
        self.page.locator('[aria-label="Open puzzle 1"]').click()
        self.page.locator("#puzzle-board button").first.wait_for()
        self.page.locator("#puzzle-result").select_option("1")
        self.page.locator("#puzzle-save-next").click()
        self.assertIn("Save edits for exercises 2, 3 in the log before continuing.",
                      self.page.locator("#puzzle-notice").inner_text())
        self.assertEqual(self.page.locator("#puzzle-result").input_value(), "1")
        self.assertIsNone(self.saved_data()["sets"][0]["exercises"][0]["score"])
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#puzzle-close").click()
        self.page.locator('[aria-label="Exercise 3 solve seconds"]').fill("")
        self.page.locator('[aria-label="Open puzzle 1"]').click()
        self.page.locator("#puzzle-board button").first.wait_for()
        self.page.locator("#puzzle-result").select_option("1")
        self.page.locator("#puzzle-save-next").click()
        self.assertIn("Save edits for exercise 2 in the log before continuing.",
                      self.page.locator("#puzzle-notice").inner_text())
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#puzzle-close").click()
        self.page.locator("#save-exercises").click()
        self.page.get_by_text("Exercises saved locally.", exact=False).wait_for()
        self.page.locator('[aria-label="Open puzzle 1"]').click()
        self.page.locator("#puzzle-board button").first.wait_for()
        self.page.locator("#puzzle-result").select_option("1")
        self.page.locator("#puzzle-save-next").click()
        self.page.locator("#puzzle-title").get_by_text("Exercise 2", exact=True).wait_for()
        exercises = self.saved_data()["sets"][0]["exercises"]
        self.assertEqual(next(item for item in exercises if item["cycle"] == 1 and item["position"] == 1)["score"], 1)
        self.assertEqual(next(item for item in exercises if item["cycle"] == 1 and item["position"] == 2)["seconds"], 12)

    def test_revealing_stops_automatic_scoring(self):
        self.data["sets"][0]["puzzles"] = {"1": chess.STARTING_FEN}
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator(".edit-puzzle").click()
        self.page.locator("#puzzle-board button").first.wait_for()
        self.page.locator("#puzzle-lines").fill("1. e4")
        self.page.locator("#puzzle-solutions-form button").click()
        self.page.get_by_text("Solution saved for all cycles.").wait_for()
        self.page.locator("#puzzle-close").click()
        self.page.locator(".open-puzzle").click()
        self.page.locator("#puzzle-board button").first.wait_for()
        for square in ("e2", "e4"):
            self.page.locator(f'#puzzle-board [data-square="{square}"]').click()
        self.page.locator("#puzzle-score-feedback").get_by_text("You followed a saved line to the end.", exact=True).wait_for()
        self.page.locator("#puzzle-reveal").click()
        feedback = self.page.locator("#puzzle-score-feedback")
        self.assertEqual(feedback.inner_text(), "Correct ✓")
        for square in ("e7", "e5"):
            self.page.locator(f'#puzzle-board [data-square="{square}"]').click()
        self.page.locator("#puzzle-history").get_by_text("e5", exact=False).wait_for()
        self.assertEqual(self.page.locator("#puzzle-result").input_value(), "1")
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#puzzle-close").click()
        self.page.locator(".open-puzzle").click()
        self.page.locator("#puzzle-board button").first.wait_for()
        self.assertEqual(feedback.inner_text(), "")
        for square in ("d2", "d4"):
            self.page.locator(f'#puzzle-board [data-square="{square}"]').click()
        self.page.locator("#puzzle-history").get_by_text("d4", exact=False).wait_for()
        self.page.locator("#puzzle-reveal").click()
        self.assertEqual(feedback.inner_text(), "Wrong ✗")
        self.page.locator('#puzzle-panel [data-puzzle-action="reset"]').click()
        self.page.wait_for_function("document.querySelector('#puzzle-history').textContent === ''")
        for square in ("e2", "e4"):
            self.page.locator(f'#puzzle-board [data-square="{square}"]').click()
        self.page.locator("#puzzle-history").get_by_text("e4", exact=False).wait_for()
        self.page.locator("#puzzle-reveal").click()
        self.assertEqual(feedback.inner_text(), "Wrong ✗")

    def test_old_points_show_as_solved_only_with_full_marks_and_are_kept(self):
        training = self.data["sets"][0]
        training["exercises"][0].update(score=1, maximum=2, date="2026-12-07")
        training["exercises"][1].update(score=2, maximum=2, date="2026-12-07")
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        result = self.page.locator('[aria-label="Exercise 1 result"]')
        self.page.locator("#cycle-select").select_option("1")
        self.assertEqual(result.input_value(), "0")
        self.page.locator("#save-exercises").click()
        self.page.get_by_text("Exercises saved locally.", exact=False).wait_for()
        first = self.saved_data()["sets"][0]["exercises"][0]
        self.assertEqual((first["score"], first["maximum"]), (1, 2))
        self.assertIn("0 / 1 solved", self.page.locator("#cycle-stats .stat").nth(2).get_attribute("title"))
        self.page.locator("#cycle-select").select_option("2")
        self.assertEqual(result.input_value(), "1")
        result.select_option("0")
        self.page.locator("#save-exercises").click()
        self.page.get_by_text("Exercises saved locally.", exact=False).wait_for()
        second = self.saved_data()["sets"][0]["exercises"][1]
        self.assertEqual((second["score"], second["maximum"]), (0, 1))

    def test_replacing_position_protects_unsaved_solution_edits(self):
        self.data["sets"][0]["puzzles"] = {"1": chess.STARTING_FEN}
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator(".edit-puzzle").click()
        self.page.locator("#puzzle-board button").first.wait_for()
        self.page.locator("#puzzle-lines").fill("1. e4")
        self.page.locator("#puzzle-text").fill("7k/P7/8/8/8/8/8/7K w - - 0 1")
        self.page.on("dialog", lambda dialog: dialog.accept() if "Replace this position" in dialog.message else dialog.dismiss())
        self.page.locator("#puzzle-import-form button").click()
        self.page.wait_for_function("document.querySelector('#puzzle-import-form button').disabled === false")
        self.assertEqual(self.page.locator("#puzzle-lines").input_value(), "1. e4")
        self.assertEqual(self.saved_data()["sets"][0]["puzzles"]["1"], chess.STARTING_FEN)

    def test_opening_progress_counts_eleven_white_moves(self):
        replay = game_replay("1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O Be7 "
                             "6. Re1 b5 7. Bb3 d6 8. c3 O-O 9. h3 Nb8 10. d4 Nbd7 11. c4 1-0")
        self.data["openings"] = [{"id": "ruy", "name": "Ruy Lopez", "color": "white", "lines": [{
            "id": "main", "name": "Main", "text": "Main line", "notes": "",
            "moves": [{"uci": move["uci"], "san": move["san"], "marked": False} for move in replay["moves"]],
        }]}]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#openings-workspace-button").click()
        self.opening_action("practice")
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
        self.assertEqual(self.page.locator("#opening-board-count").inner_text(), "0/11")
        for square in ("e2", "e4"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
        self.assertEqual(self.page.locator("#opening-board-count").inner_text(), "1/11")
        self.assertAlmostEqual(self.page.locator("#opening-board-bar").evaluate("(el) => el.value / el.max"), 1 / 11)
        self.assertTrue(self.page.locator("#opening-board-next").is_disabled())
        self.page.locator("#opening-board-back").click()
        self.page.wait_for_function("document.querySelector('#opening-board-history').textContent === '1. e4'")
        self.assertEqual(self.page.locator("#opening-board-count").inner_text(), "1/11")
        self.page.keyboard.press("ArrowLeft")
        self.page.wait_for_function("document.querySelector('#opening-board-history').textContent === 'Starting position'")
        self.assertTrue(self.page.locator("#opening-board-back").is_disabled())
        for square in ("d2", "d4"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.assertNotIn("review", self.saved_data()["openings"][0]["lines"][0])
        self.page.keyboard.press("ArrowRight")
        self.page.wait_for_function("document.querySelector('#opening-board-history').textContent === '1. e4'")
        self.page.locator("#opening-board-next").click()
        self.page.wait_for_function("document.querySelector('#opening-board-history').textContent === '1. e4 e5'")
        self.assertTrue(self.page.locator("#opening-board-next").is_disabled())
        for square in ("g1", "f3"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
        self.assertEqual(self.page.locator("#opening-board-count").inner_text(), "2/11")
        self.assertAlmostEqual(self.page.locator("#opening-board-bar").evaluate("(el) => el.value / el.max"), 2 / 11)

    def test_opening_review_schedule_and_opponent_delay(self):
        self.data["openings"] = [{"id": "colle", "name": "Colle", "color": "white", "lines": [{
            "id": "main", "name": "Main", "text": "d4 d5 Nf3", "notes": "",
            "moves": [{"uci": uci, "san": san, "marked": False}
                      for uci, san in (("d2d4", "d4"), ("d7d5", "d5"), ("g1f3", "Nf3"))],
        }]}]
        write_json(Handler.data_path, self.data)
        self.page.clock.set_fixed_time("2027-01-01T10:00:00Z")
        self.page.reload()
        self.page.locator("#openings-workspace-button").click()
        self.assertIn("1 ready for review", self.page.locator("#opening-list").inner_text())
        self.opening_action("practice")
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()

        def finish_line():
            started = self.page.evaluate("performance.now()")
            for square in ("d2", "d4"):
                self.page.locator(f'#opening-board [data-square="{square}"]').click()
            self.page.get_by_text("Opponent is thinking…", exact=True).wait_for()
            self.assertEqual(self.page.locator("#opening-board-progress").inner_text(), "1/2")
            self.assertEqual(self.page.locator("#opening-board-bar").evaluate("(el) => el.value / el.max"), 0.5)
            self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
            self.assertGreaterEqual(self.page.evaluate("performance.now()") - started, 900)
            for square in ("g1", "f3"):
                self.page.locator(f'#opening-board [data-square="{square}"]').click()
            self.page.locator("#opening-board-status").get_by_text("Next review:", exact=False).wait_for()
            self.assertEqual(self.page.locator("#opening-board-count").inner_text(), "2/2")
            self.assertEqual(self.page.locator("#opening-board-bar").evaluate("(el) => el.value / el.max"), 1)
            review = self.saved_data()["openings"][0]["lines"][0]["review"]
            self.page.locator("#opening-board-back").click()
            self.page.wait_for_function("document.querySelector('#opening-board-history').textContent === '1. d4 d5'")
            self.page.locator("#opening-board-next").click()
            self.page.wait_for_function("document.querySelector('#opening-board-history').textContent === '1. d4 d5 2. Nf3'")
            self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["review"], review)

        finish_line()
        line = self.saved_data()["openings"][0]["lines"][0]
        self.assertEqual(line["review"], {"interval": 1, "due": "2027-01-02", "needsPractice": False})
        self.page.locator("#opening-board-reset").click()
        self.page.get_by_text("0/2", exact=True).wait_for()
        self.assertEqual(self.page.locator("#opening-board-bar").evaluate("(el) => el.value"), 0)
        finish_line()
        self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["review"],
                         {"interval": 2, "due": "2027-01-03", "needsPractice": False})
        self.page.locator("#opening-board-close").click()
        self.assertIn("Review 2027-01-03", self.page.locator("#opening-view").inner_text())
        self.page.clock.set_fixed_time("2027-01-03T10:00:00Z")
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        self.assertIn("Ready for review", self.page.locator("#opening-view").inner_text())
        self.page.reload()
        self.page.clock.set_fixed_time("2027-01-03T10:00:00Z")
        self.page.locator("#openings-workspace-button").click()
        self.assertIn("1 ready for review", self.page.locator("#opening-list").inner_text())
        self.opening_action("practice")
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
        for square in ("e2", "e4"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.get_by_text("Not in this saved line. Marked for practice tomorrow; try again.").wait_for()
        self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["review"],
                         {"interval": 0, "due": "2027-01-04", "needsPractice": True})
        for square in ("d2", "d4"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
        for square in ("g1", "f3"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.locator("#opening-board-status").get_by_text("End of line.", exact=True).wait_for()
        self.assertTrue(self.saved_data()["openings"][0]["lines"][0]["review"]["needsPractice"])
        self.page.locator("#opening-board-close").click()
        self.assertIn("Needs practice", self.page.locator("#opening-view").inner_text())
        self.opening_action("practice")
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
        finish_line()
        self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["review"],
                         {"interval": 1, "due": "2027-01-04", "needsPractice": False})

    def test_opening_review_save_failure_can_retry(self):
        self.data["openings"] = [{"id": "colle", "name": "Colle", "color": "white", "lines": [{
            "id": "main", "name": "Main", "text": "d4", "notes": "",
            "moves": [{"uci": "d2d4", "san": "d4", "marked": False}],
        }]}]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#openings-workspace-button").click()
        self.opening_action("practice")
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
        self.page.route("**/api/data", lambda route: route.fulfill(status=500, json={"error": "Storage unavailable"}), times=1)
        for square in ("e2", "e4"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.get_by_text("Could not save review: Storage unavailable", exact=True).wait_for()
        self.page.locator("#opening-board-close").click()
        self.assertTrue(self.page.locator("#opening-board-section").is_visible())
        self.assertNotIn("review", self.saved_data()["openings"][0]["lines"][0])
        self.page.locator("#opening-review-retry").click()
        self.page.get_by_text("Not in this saved line. Marked for practice tomorrow; try again.").wait_for()
        self.assertTrue(self.saved_data()["openings"][0]["lines"][0]["review"]["needsPractice"])
        self.page.locator("#opening-board-close").click()
        self.assertTrue(self.page.locator("#opening-view").is_visible())

    def test_opening_review_backup_and_line_edit(self):
        self.data["openings"] = [{"id": "colle", "name": "Colle", "color": "white", "lines": [{
            "id": "main", "name": "Main", "text": "d4 d5", "notes": "",
            "moves": [{"uci": uci, "san": san, "marked": False}
                      for uci, san in (("d2d4", "d4"), ("d7d5", "d5"))],
            "review": {"interval": 3, "due": "2027-01-04", "needsPractice": False},
        }]}]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        invalid = copy.deepcopy(self.data)
        invalid["openings"][0]["lines"][0]["review"]["due"] = "2027-02-30"
        self.assertIn("invalid openings", self.page.evaluate(
            "(data) => { try { validateData(data); return 'valid'; } catch (e) { return e.message; } }", invalid))
        with self.page.expect_download() as backup_event:
            self.page.locator("#backup-button").click()
        with open(backup_event.value.path(), encoding="utf-8") as file:
            self.assertEqual(json.load(file)["openings"][0]["lines"][0]["review"]["interval"], 3)
        self.page.locator("#openings-workspace-button").click()
        self.opening_action("edit")
        self.page.locator("#opening-board button").first.wait_for()
        self.page.locator("#opening-move-note").fill("Centre")
        self.page.get_by_text("Note saved.", exact=True).wait_for()
        self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["review"]["interval"], 3)
        for square in ("g1", "f3"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.get_by_text("Black to move. Move saved.", exact=True).wait_for()
        self.assertNotIn("review", self.saved_data()["openings"][0]["lines"][0])

    def test_opening_lines_notes_and_manual_practice(self):
        self.page.locator("#openings-workspace-button").click()
        self.page.locator("#opening-create-menu > summary").click()
        self.page.locator("#opening-name").fill("Colle")
        self.page.locator("#opening-create-form button").click()
        self.page.get_by_text("Opening saved.", exact=True).wait_for()
        self.page.locator("#opening-line-name").fill("Main line")
        self.page.locator("#opening-line-start").click()
        self.page.locator("#opening-board button").first.wait_for()
        for square in ("d2", "d4"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.get_by_text("Black to move. Move saved.", exact=True).wait_for()
        self.page.locator("#opening-move-note").fill("Control the centre")
        self.page.get_by_text("Note saved.", exact=True).wait_for()
        for square in ("d7", "d5"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.get_by_text("White to move. Move saved.", exact=True).wait_for()
        for square in ("g1", "f3"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.get_by_text("Black to move. Move saved.", exact=True).wait_for()
        self.page.locator("#opening-move-note").fill("Develop")
        self.page.get_by_text("Note saved.", exact=True).wait_for()
        self.opening_action("study")
        self.page.locator("#opening-board-next").click()
        self.page.get_by_text("Control the centre", exact=True).wait_for()
        self.opening_action("practice")
        self.page.locator("#opening-board-status").get_by_text("Your move.").wait_for()
        self.assertTrue(self.page.locator("#opening-heading").is_hidden())
        self.assertTrue(self.page.locator("#opening-list").is_hidden())
        self.assertTrue(self.page.locator("#opening-detail-heading").is_hidden())
        self.assertEqual(self.page.locator("#opening-board-history").inner_text(), "Starting position")
        self.assertEqual(self.page.locator("#opening-board-close").inner_text(), "Back to lines")
        for square in ("e2", "e4"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.get_by_text("Not in this saved line. Marked for practice tomorrow; try again.").wait_for()
        self.assertEqual(self.page.locator("#opening-board-history").inner_text(), "Starting position")
        for square in ("d2", "d4"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
        self.assertEqual(self.page.locator("#opening-board-count").inner_text(), "1/2")
        self.assertEqual(self.page.locator("#opening-board-history").inner_text(), "1. d4 d5")
        self.page.locator("#opening-board-reset").click()
        self.page.get_by_text("0/2", exact=True).wait_for()
        self.page.wait_for_function("document.querySelector('#opening-board-history').textContent === 'Starting position'")
        self.assertEqual(self.page.locator("#opening-board-history").inner_text(), "Starting position")
        for square in ("d2", "d4"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
        for square in ("g1", "f3"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.locator("#opening-board-status").get_by_text("End of line.", exact=False).wait_for()
        self.assertEqual(self.page.locator("#opening-board-history").inner_text(), "1. d4 d5 2. Nf3")
        self.page.locator("#opening-board-close").click()
        self.assertTrue(self.page.locator("#opening-view").is_visible())
        self.assertTrue(self.page.locator("#opening-list").is_hidden())
        self.assertTrue(self.page.locator("#opening-board-section").is_hidden())
        self.assertTrue(self.page.get_by_label("Options for Main line").evaluate("(el) => document.activeElement === el"))
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["notes"], "Control the centre\n\nDevelop")
        self.assertTrue(self.page.locator("#opening-list [data-opening-id]").is_visible())

    def test_opening_review_ignores_lines_without_a_move_for_the_player(self):
        self.data["openings"] = [{"id": "black", "name": "Black", "color": "black", "lines": [{
            "id": "main", "name": "Incomplete", "text": "e4", "notes": "",
            "moves": [{"uci": "e2e4", "san": "e4", "marked": False}],
        }]}]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#openings-workspace-button").click()
        self.assertNotIn("ready for review", self.page.locator("#opening-list").inner_text())
        self.page.locator('[data-opening-action="open-opening"]').click()
        self.page.get_by_label("Options for Incomplete").click()
        self.assertTrue(self.page.locator('[data-opening-action="practice"]').is_disabled())

    def test_opening_practice_plays_first_move_for_black(self):
        self.page.locator("#openings-workspace-button").click()
        self.page.locator("#opening-create-menu > summary").click()
        self.page.locator("#opening-name").fill("Black repertoire")
        self.page.locator("#opening-color").select_option("black")
        self.page.locator("#opening-create-form button").click()
        self.page.get_by_text("Opening saved.", exact=True).wait_for()
        self.page.locator("#opening-line-name").fill("Reply")
        self.page.locator("#opening-line-start").click()
        self.page.locator("#opening-board button").first.wait_for()
        for square in ("e2", "e4"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.get_by_text("Black to move. Move saved.", exact=True).wait_for()
        for square in ("e7", "e5"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.get_by_text("White to move. Move saved.", exact=True).wait_for()
        self.opening_action("practice")
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
        self.assertEqual(self.page.locator("#opening-board-count").inner_text(), "0/1")
        self.assertEqual(self.page.locator("#opening-board-bar").evaluate("(el) => el.value"), 0)
        self.assertNotIn("review", self.saved_data()["openings"][0]["lines"][0])
        for square in ("e7", "e5"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.locator("#opening-board-status").get_by_text("End of line.", exact=False).wait_for()
        self.assertEqual(self.page.locator("#opening-board-count").inner_text(), "1/1")
        self.assertEqual(self.page.locator("#opening-board-bar").evaluate("(el) => el.value / el.max"), 1)
        self.page.locator("#home-workspace-button").click()
        self.page.locator("#openings-workspace-button").click()
        self.assertTrue(self.page.locator("#opening-list").is_visible())
        self.assertTrue(self.page.locator("#opening-board-section").is_hidden())

    def test_create_and_edit_opening_line_on_board(self):
        self.page.locator("#openings-workspace-button").click()
        self.page.locator("#opening-create-menu > summary").click()
        self.page.locator("#opening-name").fill("Colle")
        self.page.locator("#opening-create-form button").click()
        self.page.get_by_text("Opening saved.", exact=True).wait_for()
        self.page.locator("#opening-line-name").fill("Main line")
        self.assertEqual(self.page.locator("#opening-text-import").count(), 0)
        self.page.locator("#opening-line-name").press("Enter")
        self.page.get_by_text("Line created.", exact=False).wait_for()
        self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["moves"], [])
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator('#opening-list [data-opening-action="open-opening"]').first.click()
        self.assertTrue(self.page.locator('[data-opening-action="study"]').is_disabled())
        self.opening_action("edit")
        self.page.locator("#opening-board button").first.wait_for()
        for square in ("d2", "d4"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.get_by_text("Black to move. Move saved.", exact=True).wait_for()
        self.page.locator("#opening-move-note").fill("Control the centre\nPrepare development")
        self.page.get_by_text("Note saved.", exact=True).wait_for()
        for square in ("d7", "d5"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.get_by_text("White to move. Move saved.", exact=True).wait_for()
        line = self.saved_data()["openings"][0]["lines"][0]
        self.assertEqual([move["san"] for move in line["moves"]], ["d4", "d5"])
        self.assertEqual(line["moveNotes"][0], "Control the centre\nPrepare development")
        self.page.locator("#opening-board-back").click()
        self.page.wait_for_function("document.querySelector('#opening-board-history').textContent === '1. d4'")
        self.assertEqual(self.page.locator("#opening-move-note").input_value(), "Control the centre\nPrepare development")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        for square in ("g8", "f6"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.assertEqual([move["san"] for move in self.saved_data()["openings"][0]["lines"][0]["moves"]], ["d4", "d5"])
        self.page.once("dialog", lambda dialog: dialog.accept())
        for square in ("g8", "f6"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.get_by_text("White to move. Move saved.", exact=True).wait_for()
        self.assertEqual([move["san"] for move in self.saved_data()["openings"][0]["lines"][0]["moves"]], ["d4", "Nf6"])
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#opening-board-remove").click()
        self.assertEqual(len(self.saved_data()["openings"][0]["lines"][0]["moves"]), 2)
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#opening-board-remove").click()
        self.page.get_by_text("Move removed and saved.").wait_for()
        line = self.saved_data()["openings"][0]["lines"][0]
        self.assertEqual([move["san"] for move in line["moves"]], ["d4"])
        self.assertEqual(line["moveNotes"][0], "Control the centre\nPrepare development")
        self.page.locator("#opening-board-close").click()
        self.opening_action("study")
        self.page.locator("#opening-board-next").click()
        self.page.get_by_text("Control the centre\nPrepare development", exact=True).wait_for()
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.opening_action("edit")
        self.page.locator("#opening-board-history").get_by_text("1. d4", exact=True).wait_for()
        self.assertEqual(self.page.locator("#opening-move-note").input_value(), "Control the centre\nPrepare development")

    def test_opening_note_autosave_failure_can_retry_and_navigation_saves(self):
        self.page.locator("#openings-workspace-button").click()
        self.page.locator("#opening-create-menu > summary").click()
        self.page.locator("#opening-name").fill("Repertoire")
        self.page.locator("#opening-create-form button").click()
        self.page.get_by_text("Opening saved.", exact=True).wait_for()
        self.page.locator("#opening-line-name").fill("Line")
        self.page.locator("#opening-line-start").click()
        self.page.locator("#opening-board button").first.wait_for()
        for square in ("e2", "e4"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.get_by_text("Black to move. Move saved.", exact=True).wait_for()

        def fail_save(route):
            route.fulfill(status=500, json={"error": "Storage unavailable"})

        self.page.route("**/api/data", fail_save, times=1)
        self.page.locator("#opening-move-note").fill("A useful idea")
        self.page.get_by_text("Could not save note: Storage unavailable").wait_for()
        self.assertEqual(self.page.locator("#opening-move-note").input_value(), "A useful idea")
        self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["notes"], "")
        self.page.locator("#opening-note-retry").click()
        self.page.get_by_text("Note saved.", exact=True).wait_for()
        self.page.locator("#opening-move-note").fill("Updated idea")
        self.page.locator("#opening-board-back").click()
        self.page.locator("#opening-board-history").get_by_text("Starting position", exact=True).wait_for()
        self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["moveNotes"], ["Updated idea"])
        self.page.locator("#opening-board-next").click()
        self.page.wait_for_function("document.querySelector('#opening-board-history').textContent === '1. e4'")
        self.assertEqual(self.page.locator("#opening-move-note").input_value(), "Updated idea")

    def test_opening_study_renders_markdown_and_edits_each_move_note(self):
        markdown = "## Plan\n\n- **Develop** the knight\n\n| Move | Idea |\n| --- | --- |\n| Nc3 | Centre |"
        review = {"interval": 2, "due": "2027-01-04", "needsPractice": False}
        self.data["openings"] = [{"id": "colle", "name": "Colle", "color": "white", "lines": [{
            "id": "main", "name": "Main", "text": "d4 d5", "notes": "",
            "moves": [{"uci": "d2d4", "san": "d4", "marked": False},
                      {"uci": "d7d5", "san": "d5", "marked": False}],
            "moveNotes": [markdown, ""], "review": review,
        }]}]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#openings-workspace-button").click()
        self.opening_action("study")
        self.page.locator("#opening-board-status").get_by_text("White to move.", exact=True).wait_for()
        self.assertTrue(self.page.locator("#opening-note-editor").is_hidden())
        self.page.locator("#opening-board-next").click()
        preview = self.page.locator("#opening-board-note")
        preview.locator("table").wait_for()
        self.assertEqual(preview.locator("h2").inner_text(), "Plan")
        self.assertEqual(preview.locator("li strong").inner_text(), "Develop")
        self.assertEqual(preview.locator("td").all_inner_texts(), ["Nc3", "Centre"])
        self.assertTrue(self.page.locator("#opening-board-editor").is_hidden())
        self.assertEqual(self.page.locator("#opening-note-edit").inner_text(), "Edit note")
        self.assertTrue(self.page.locator("#opening-note-editor").is_hidden())
        self.page.locator("#opening-note-edit").click()
        self.assertTrue(preview.is_hidden())
        field = self.page.locator("#opening-move-note")
        self.assertEqual(field.input_value(), markdown)
        self.page.clock.install(time="2027-01-02T12:00:00Z")
        self.page.clock.pause_at("2027-01-02T12:00:01Z")
        field.fill("**Updated** pla")
        self.page.clock.run_for(2999)
        self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["moveNotes"][0], markdown)
        field.press("n")
        self.page.clock.run_for(2999)
        self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["moveNotes"][0], markdown)
        self.page.clock.run_for(1)
        self.page.get_by_text("Note saved.", exact=True).wait_for()
        self.page.clock.resume()
        self.page.locator("#opening-board-next").click()
        self.page.wait_for_function("document.querySelector('#opening-board-history').textContent === '1. d4 d5'")
        self.assertEqual(field.input_value(), "")
        self.assertEqual(preview.inner_text(), "")
        self.assertEqual(self.page.locator("#opening-note-edit").inner_text(), "Add note")
        self.page.locator("#opening-note-edit").click()
        field.fill("Black **claims space**")
        self.page.get_by_text("Note saved.", exact=True).wait_for()
        self.assertTrue(preview.is_hidden())
        self.page.locator("#opening-note-done").click()
        self.assertTrue(self.page.locator("#opening-note-editor").is_hidden())
        self.assertEqual(self.page.locator("#opening-note-edit").inner_text(), "Edit note")
        self.assertEqual(preview.locator("strong").inner_text(), "claims space")
        self.page.locator("#opening-board-back").click()
        preview.locator("strong").get_by_text("Updated", exact=True).wait_for()
        self.assertEqual(field.input_value(), "**Updated** plan")
        line = self.saved_data()["openings"][0]["lines"][0]
        self.assertEqual(line["moveNotes"], ["**Updated** plan", "Black **claims space**"])
        self.assertEqual(line["review"], review)
        self.page.reload()
        self.page.locator("#openings-workspace-button").click()
        self.opening_action("study")
        self.page.locator("#opening-board-next").click()
        preview.locator("strong").get_by_text("Updated", exact=True).wait_for()
        self.opening_action("practice")
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
        self.assertTrue(self.page.locator("#opening-note-editor").is_hidden())
        self.assertEqual(preview.inner_text(), "")

    def test_opening_study_note_save_failure_retains_text_and_blocks_navigation(self):
        self.data["openings"] = [{"id": "colle", "name": "Colle", "color": "white", "lines": [{
            "id": "main", "name": "Main", "text": "d4", "notes": "",
            "moves": [{"uci": "d2d4", "san": "d4", "marked": False}],
        }]}]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#openings-workspace-button").click()
        self.opening_action("study")
        self.page.locator("#opening-board-next").click()
        self.page.locator("#opening-note-edit").click()
        field = self.page.locator("#opening-move-note")
        self.page.route("**/api/data", lambda route: route.fulfill(status=500, json={"error": "Storage unavailable"}))
        field.fill("Keep **this idea**")
        self.page.get_by_text("Could not save note: Storage unavailable", exact=True).wait_for()
        self.page.locator("#opening-board-back").click()
        self.page.get_by_text("Could not save note: Storage unavailable", exact=True).wait_for()
        self.assertEqual(field.input_value(), "Keep **this idea**")
        self.assertEqual(self.page.locator("#opening-board-history").inner_text(), "1. d4")
        self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["notes"], "")
        self.page.locator("#opening-note-done").click()
        self.assertTrue(self.page.locator("#opening-note-editor").is_visible())
        self.page.unroute("**/api/data")
        self.page.locator("#opening-note-retry").click()
        self.page.get_by_text("Note saved.", exact=True).wait_for()
        self.assertTrue(self.page.locator("#opening-board-note").is_hidden())
        self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["moveNotes"], ["Keep **this idea**"])
        self.page.locator("#opening-note-done").click()
        self.assertTrue(self.page.locator("#opening-note-editor").is_hidden())
        self.page.locator("#opening-board-note strong").get_by_text("this idea", exact=True).wait_for()

    def test_opening_history_numbers_complete_and_partial_moves(self):
        board = chess.Board()
        moves = []
        for san in ("d4", "d5", "Nf3", "Nf6", "e3", "e6"):
            move = board.parse_san(san)
            moves.append({"uci": move.uci(), "san": board.san(move), "marked": False})
            board.push(move)
        self.data["openings"] = [{"id": "opening", "name": "Colle", "color": "white",
                                  "lines": [{"id": "line", "name": "Main", "text": "d4 d5 Nf3 Nf6 e3 e6",
                                             "notes": "", "moves": moves}]}]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#openings-workspace-button").click()
        self.opening_action("edit")
        history = self.page.locator("#opening-board-history")
        history.get_by_text("1. d4 d5 2. Nf3 Nf6 3. e3 e6", exact=True).wait_for()
        self.page.locator("#opening-board-back").click()
        history.get_by_text("1. d4 d5 2. Nf3 Nf6 3. e3", exact=True).wait_for()
        self.assertEqual(self.saved_data()["openings"][0]["lines"][0]["moves"], moves)

    def test_opening_cards_show_counts_and_group_lines_by_moves(self):
        def line(identifier, sans, source=None):
            board = chess.Board()
            moves = []
            for san in sans:
                move = board.parse_san(san)
                moves.append({"uci": move.uci(), "san": san, "marked": False})
                board.push(move)
            return {"id": identifier, "name": identifier, "text": " ".join(sans),
                    "notes": "", "moves": moves, **({"source": source} if source else {})}
        self.data["openings"] = [
            {"id": "white", "name": "Colle", "color": "white", "lines": [
                line("Main", ["d4", "d5", "Nf3", "Nf6"]),
                line("Second", ["d4", "d5", "Nf3", "Nf6", "e3"]),
                line("Other", ["d4", "d5", "Nf3", "Nc6"]),
                line("Short", ["d4"]),
                line("New variation", []),
                line("Game", ["d4", "d5", "Nf3", "Nc6"], "game")]},
            {"id": "black", "name": "French", "color": "black", "lines": [
                line("Reply", ["e4"])]},
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#openings-workspace-button").click()
        white = self.page.locator('#opening-list [data-opening-id="white"]')
        black = self.page.locator('#opening-list [data-opening-id="black"]')
        self.assertIn("6 lines", white.inner_text())
        self.assertIn("0 linked games", white.inner_text())
        self.assertIn("1 line", black.inner_text())
        self.assertEqual(self.page.locator("#opening-list .opening-line-row").count(), 0)
        white.click(position={"x": 8, "y": 110})
        view = self.page.locator("#opening-view")
        self.assertTrue(self.page.locator("#opening-list").is_hidden())
        groups = view.locator(".opening-group")
        self.assertEqual(groups.locator("h4").all_text_contents(),
                         ["2... Nf6", "2... Nc6", "Ends before this move", "No moves yet", "Lines"])
        self.assertEqual(groups.nth(0).locator(".opening-line-row strong").all_text_contents(), ["Main", "Second"])
        self.assertEqual(groups.nth(1).locator(".opening-line-row strong").all_text_contents(), ["Other"])
        self.assertEqual(groups.nth(2).locator(".opening-line-row strong").all_text_contents(), ["Short"])
        self.assertEqual(groups.nth(4).locator(".opening-line-row strong").all_text_contents(), ["Game"])
        self.assertIn("From games", view.inner_text())
        self.assertTrue(view.locator('[data-line-id="New variation"][data-opening-action="study"]').is_disabled())

        view.locator('[data-opening-action="add-line"]').click()
        self.page.locator("#opening-line-name").fill("Unsaved")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#opening-line-cancel").click()
        self.assertEqual(self.page.locator("#opening-line-name").input_value(), "Unsaved")
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#opening-line-cancel").click()
        self.assertTrue(view.is_visible())
        view.locator('[data-opening-action="back-to-openings"]').click()
        black.get_by_label("Options for French").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        black.locator('[data-opening-action="delete-opening"]').click()
        self.page.get_by_text("Opening deleted.", exact=True).wait_for()
        self.assertEqual([opening["id"] for opening in self.saved_data()["openings"]], ["white"])
        white.locator('[data-opening-action="open-opening"]').click()
        view.get_by_label("Options for Other").click()
        self.page.keyboard.press("Escape")
        self.assertFalse(view.get_by_label("Options for Other").locator("xpath=..").evaluate("(menu) => menu.open"))
        view.get_by_label("Options for Other").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        view.locator('[data-line-id="Other"][data-opening-action="delete"]').click()
        self.page.get_by_text("Opening line deleted.", exact=True).wait_for()
        self.assertNotIn("Other", [item["id"] for item in self.saved_data()["openings"][0]["lines"]])
        self.assertEqual(view.locator(".opening-group h4").all_text_contents(), ["Lines", "No moves yet", "Lines"])

    def test_opening_card_fits_title_and_wraps_when_needed(self):
        title = "Colle-Zukertort"
        long_title = "A much longer opening name that needs more room"
        self.data["openings"] = [
            {"id": "short", "name": "Colle", "color": "white", "lines": []},
            {"id": "colle", "name": title, "color": "white", "lines": []},
            {"id": "long", "name": long_title, "color": "white", "lines": []},
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#openings-workspace-button").click()
        short = self.page.locator('#opening-list [data-opening-id="short"]')
        card = self.page.locator('#opening-list [data-opening-id="colle"]')
        long_card = self.page.locator('#opening-list [data-opening-id="long"]')
        line_count = "(el) => { const range = document.createRange(); range.selectNodeContents(el); return range.getClientRects().length; }"
        self.assertEqual(card.locator("strong").evaluate(line_count), 1)
        self.assertEqual(long_card.locator("strong").evaluate(line_count), 1)
        self.assertGreater(card.bounding_box()["width"], short.bounding_box()["width"])
        self.assertGreater(long_card.bounding_box()["width"], card.bounding_box()["width"])

        self.page.set_viewport_size({"width": 320, "height": 800})
        self.assertGreater(long_card.locator("strong").evaluate(line_count), 1)
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
        long_card.get_by_label(f"Options for {long_title}").click()
        self.assertTrue(long_card.locator('[data-opening-action="delete-opening"]').is_visible())

    def test_opening_detail_fits_line_names_and_wraps_when_needed(self):
        line_name = "2... Nf6 with 6... Bf5 (Reverse London)"
        self.data["openings"] = [
            {"id": "white", "name": "Colle", "color": "white", "lines": [
                {"id": "main", "name": line_name, "text": "", "notes": "", "moves": []}]},
            {"id": "black", "name": "French", "color": "black", "lines": []},
            {"id": "long", "name": "Long", "color": "white", "lines": [
                {"id": "long-line", "name": "N" * 160, "text": "", "notes": "", "moves": []}]},
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#openings-workspace-button").click()
        card = self.page.locator('#opening-list [data-opening-id="white"]')
        short_card = self.page.locator('#opening-list [data-opening-id="black"]')
        self.assertEqual(card.bounding_box()["width"], short_card.bounding_box()["width"])
        card.locator('[data-opening-action="open-opening"]').click()
        view = self.page.locator("#opening-view")
        name = view.locator(".opening-line-row strong")
        line_count = "(el) => { const range = document.createRange(); range.selectNodeContents(el); return range.getClientRects().length; }"
        self.assertEqual(name.evaluate(line_count), 1)
        self.page.set_viewport_size({"width": 320, "height": 800})
        self.assertGreater(name.evaluate(line_count), 1)
        view.get_by_label(f"Options for {line_name}").click()
        self.assertTrue(view.locator('[data-opening-action="edit"]').is_visible())
        self.assertEqual(self.page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), True)

    def test_puzzle_analysis_stops_timer_and_follows_engine_lines(self):
        fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        self.data["sets"][0]["puzzles"] = {"1": fen}
        write_json(Handler.data_path, self.data)
        requests = []

        def stream(route):
            payload = route.request.post_data_json
            requests.append(payload)
            moves = payload["moves"]
            if not moves:
                options = [
                    {"index": 2, "move": "d2d4", "moves": ["d2d4"], "line": "1. d4", "description": "Pawn to d4"},
                    {"index": 1, "move": "e2e4", "moves": ["e2e4", "e7e5"], "line": "1. e4 e5", "description": "Pawn to e4"},
                ]
            elif moves == ["e2e4"]:
                options = [{"index": 1, "move": "e7e5", "moves": ["e7e5"], "line": "1... e5", "description": "Pawn to e5"}]
            else:
                options = [{"index": 1, "move": "g1f3", "moves": ["g1f3"], "line": "2. Nf3", "description": "Knight to f3"}]
            records = [{**item, "depth": 16, "cp": 50, "mate": None} for item in options]
            records.append({"complete": True, "depth": 16})
            route.fulfill(content_type="application/x-ndjson", body="\n".join(map(json.dumps, records)) + "\n")

        self.page.route("**/api/stream-position", stream)
        self.page.set_viewport_size({"width": 1365, "height": 768})
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.clock.install()
        self.page.locator("#tracker-workspace-button").click()
        self.page.locator(".open-puzzle").click()
        self.page.wait_for_selector("#puzzle-board button")
        board = self.page.locator("#puzzle-board .explorer-board")
        self.assertGreater(board.bounding_box()["width"], 450)
        controls = self.page.locator("#puzzle-board + .explorer-controls").bounding_box()
        dialog = self.page.locator("#puzzle-dialog").bounding_box()
        self.assertLessEqual(controls["y"] + controls["height"], dialog["y"] + dialog["height"])
        self.assertEqual(requests, [])
        self.page.locator("#puzzle-timer").click()
        self.page.clock.run_for(4000)
        self.page.locator("#puzzle-analyse").click()
        self.page.wait_for_function("document.querySelector('#puzzle-analysis-status').textContent === 'Analysis complete.'")
        self.assertEqual(self.page.locator("#puzzle-timer").inner_text(), "Start")
        self.assertGreaterEqual(int(self.page.locator('[aria-label="Exercise 1 solve seconds"]').input_value()), 4)
        self.assertEqual(requests[0]["moves"], [])
        self.assertEqual(requests[0]["fen"], fen)
        self.assertGreater(board.bounding_box()["width"], 450)
        self.page.set_viewport_size({"width": 390, "height": 844})
        bounds = board.bounding_box()
        self.assertGreaterEqual(bounds["x"], 0)
        self.assertLessEqual(bounds["x"] + bounds["width"], 390)
        self.page.set_viewport_size({"width": 1365, "height": 768})
        self.assertEqual(self.page.locator("#puzzle-analysis-lines .explorer-line").first.get_attribute("data-puzzle-line"), "1")
        self.assertIn("+0.50", self.page.locator('#puzzle-analysis-lines [data-puzzle-line="1"]').inner_text())

        self.page.locator('#puzzle-analysis-lines [data-puzzle-line="1"] summary').click()
        self.page.locator('#puzzle-analysis-lines [data-puzzle-line="1"] .variation-move').nth(1).click()
        self.page.wait_for_function("document.querySelector('#puzzle-history').textContent.includes('e4 e5')")
        self.page.wait_for_function("document.querySelector('#puzzle-analysis-status').textContent === 'Analysis complete.'")
        self.assertEqual(requests[-1]["moves"], ["e2e4", "e7e5"])
        self.page.locator('[data-puzzle-action="back"]').click()
        self.page.wait_for_function("document.querySelector('#puzzle-history').textContent === 'Moves: 1. e4'")
        self.page.wait_for_function("document.querySelector('#puzzle-analysis-status').textContent === 'Analysis complete.'")
        self.assertEqual(requests[-1]["moves"], ["e2e4"])
        self.page.locator('[data-puzzle-action="flip"]').click()
        self.assertIn("+0.50", self.page.locator('#puzzle-analysis-lines [data-puzzle-line="1"]').inner_text())
        self.page.locator("#puzzle-timer").click()
        self.assertTrue(self.page.locator("#puzzle-analysis").is_hidden())
        self.assertEqual(self.page.locator("#puzzle-timer").inner_text(), "Stop")
        self.page.locator("#puzzle-timer").click()
        self.assertEqual(self.saved_data()["sets"][0]["puzzles"]["1"], fen)
        self.assertIsNone(self.saved_data()["sets"][0]["exercises"][0]["score"])

    def test_puzzle_analysis_error_retry_and_close_cancels_engine(self):
        fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR b KQkq - 0 1"
        self.data["sets"][0]["puzzles"] = {"1": fen}
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#tracker-workspace-button").click()
        self.page.locator(".open-puzzle").click()
        self.page.wait_for_selector("#puzzle-board button")
        self.page.evaluate("""() => {
          const original = window.fetch.bind(window);
          let attempts = 0;
          window.engineAborts = 0;
          window.fetch = (url, options) => {
            if (url !== "/api/stream-position") return original(url, options);
            if (++attempts === 1) return Promise.resolve(new Response(
              JSON.stringify({error: "Stockfish unavailable"}), {status: 500}));
            return Promise.resolve(new Response(new ReadableStream({
              start(controller) {
                controller.enqueue(new TextEncoder().encode(JSON.stringify({
                  index: 1, depth: 8, move: "e7e5", moves: ["e7e5"], line: "1... e5",
                  description: "Pawn to e5", cp: 10, mate: null
                }) + "\\n"));
                options.signal.addEventListener("abort", () => {
                  window.engineAborts++;
                  controller.error(new DOMException("Aborted", "AbortError"));
                }, {once: true});
              }
            })));
          };
        }""")
        self.page.locator("#puzzle-analyse").click()
        self.page.wait_for_function("document.querySelector('#puzzle-analysis-status').textContent.includes('Stockfish unavailable')")
        self.page.locator("#puzzle-analysis-retry").click()
        self.page.wait_for_selector('#puzzle-analysis-lines [data-puzzle-line="1"]')
        self.assertIn("-0.10", self.page.locator('#puzzle-analysis-lines [data-puzzle-line="1"]').inner_text())
        self.page.locator('[data-puzzle-action="flip"]').click()
        self.assertIn("-0.10", self.page.locator('#puzzle-analysis-lines [data-puzzle-line="1"]').inner_text())
        self.page.locator("#puzzle-timer").click()
        self.assertEqual(self.page.evaluate("window.engineAborts"), 1)
        self.assertTrue(self.page.locator("#puzzle-analysis").is_hidden())
        self.page.locator("#puzzle-analyse").click()
        self.page.wait_for_selector('#puzzle-analysis-lines [data-puzzle-line="1"]')
        self.page.locator("#puzzle-close").click()
        self.assertEqual(self.page.evaluate("window.engineAborts"), 2)
        self.page.locator(".open-puzzle").click()
        self.page.wait_for_selector("#puzzle-board button")
        self.assertTrue(self.page.locator("#puzzle-analysis").is_hidden())

    def test_puzzle_import_pgn_with_inline_result(self):
        fen = "3rrk2/R4ppB/7p/1p2N1q1/nPbP1p2/2PQ1P2/6PP/4R1K1 w - - 0 1"
        self.page.locator(".open-puzzle").click()
        self.page.locator("#puzzle-text").fill(f'[SetUp "1"]\n[FEN "{fen}"] *')
        self.page.locator("#puzzle-import-form button").click()
        self.page.get_by_text("Position saved. Check the board and side to move.").wait_for()
        self.assertEqual(self.saved_data()["sets"][0]["puzzles"]["1"], fen)
        self.assertEqual(self.page.locator("#puzzle-turn").inner_text(), "White to move")

    def test_puzzle_import_blocks_shared_selectors_until_saved(self):
        self.page.evaluate("""() => {
            const originalFetch = window.fetch;
            window.fetch = (...args) => args[0] === "/api/import-puzzle"
                ? new Promise(resolve => { window.releasePuzzleImport = () => resolve(originalFetch(...args)); })
                : originalFetch(...args);
        }""")
        self.page.locator(".open-puzzle").click()
        self.page.locator("#puzzle-text").fill("7k/P7/8/8/8/8/8/7K w - - 0 1")
        self.page.locator("#puzzle-import-form button").click()
        self.page.wait_for_function("typeof window.releasePuzzleImport === 'function'")
        self.assertTrue(self.page.locator("#tracker-workspace").evaluate("(tracker) => tracker.inert"))
        self.page.evaluate("window.releasePuzzleImport()")
        self.page.get_by_text("Position saved. Check the board and side to move.").wait_for()
        self.assertFalse(self.page.locator("#tracker-workspace").evaluate("(tracker) => tracker.inert"))

    def test_puzzle_moves_take_their_number_from_the_saved_solution(self):
        self.data["sets"][0]["puzzles"] = {"1": chess.STARTING_FEN}
        self.data["sets"][0]["solutions"] = {"1": {
            "fen": chess.STARTING_FEN, "text": "23. e4", "checkmarks": 0,
            "lines": [[{"uci": "e2e4", "san": "e4", "marked": False}]],
        }}
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator(".open-puzzle").click()
        self.page.locator('#puzzle-board [data-square="e2"]').click()
        self.page.locator('#puzzle-board [data-square="e4"]').click()
        self.page.get_by_text("Moves: 23. e4", exact=True).wait_for()

    def test_puzzle_turn_is_only_shown_at_start(self):
        fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR b KQkq - 0 17"
        self.page.locator(".open-puzzle").click()
        self.page.locator("#puzzle-text").fill(fen)
        self.page.locator("#puzzle-import-form button").click()
        self.page.get_by_text("Position saved. Check the board and side to move.").wait_for()
        self.page.locator("#puzzle-close").click()
        self.page.locator(".open-puzzle").click()
        label = self.page.locator("#puzzle-turn")
        self.page.get_by_text("Black to move", exact=True).wait_for()
        self.assertTrue(label.is_visible())
        self.assertEqual(label.inner_text(), "Black to move")
        self.assertLess(label.bounding_box()["y"], self.page.locator("#puzzle-board").bounding_box()["y"])
        white_piece = self.page.locator('#puzzle-board [aria-label="e2 white pawn"] .chess-piece')
        black_piece = self.page.locator('#puzzle-board [aria-label="e7 black pawn"] .chess-piece')
        self.assertTrue(white_piece.is_visible())
        self.assertTrue(black_piece.is_visible())
        self.assertEqual(white_piece.get_attribute("aria-hidden"), "true")
        self.assertNotEqual(white_piece.evaluate("(piece) => getComputedStyle(piece).color"),
                            black_piece.evaluate("(piece) => getComputedStyle(piece).color"))
        self.page.locator('#puzzle-board [data-square="e7"]').click()
        self.page.locator('#puzzle-board [data-square="e5"]').click()
        self.page.get_by_text("Moves: 17... e5", exact=True).wait_for()
        self.assertTrue(label.is_hidden())
        self.page.locator('#puzzle-board [data-square="e2"]').click()
        self.page.locator('#puzzle-board [data-square="e4"]').click()
        self.page.get_by_text("Moves: 17... e5 18. e4", exact=True).wait_for()
        self.page.locator('#puzzle-board [data-square="g8"]').click()
        self.page.locator('#puzzle-board [data-square="f6"]').click()
        self.page.get_by_text("Moves: 17... e5 18. e4 Nf6", exact=True).wait_for()
        self.page.locator('[data-puzzle-action="back"]').click()
        self.page.get_by_text("Moves: 17... e5 18. e4", exact=True).wait_for()
        self.page.locator('[data-puzzle-action="reset"]').click()
        self.page.get_by_text("Black to move", exact=True).wait_for()
        self.page.locator('#puzzle-board [data-square="e7"]').click()
        self.page.locator('#puzzle-board [data-square="e5"]').click()
        self.page.get_by_text("Moves: 17... e5", exact=True).wait_for()
        self.page.locator('[data-puzzle-action="reset"]').click()
        self.page.get_by_text("Black to move", exact=True).wait_for()

    def test_puzzle_import_invalid_and_stale_saves_preserve_draft(self):
        self.page.locator(".open-puzzle").click()
        self.page.locator("#puzzle-text").fill("invalid position")
        self.page.locator("#puzzle-import-form button").click()
        self.page.locator("#puzzle-status.error-text").wait_for()
        self.assertEqual(self.page.locator("#puzzle-text").input_value(), "invalid position")
        self.assertNotIn("puzzles", self.saved_data()["sets"][0])
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#puzzle-close").click()
        self.assertTrue(self.page.locator("#puzzle-panel").is_visible())
        updated = self.saved_data()
        updated["sets"][0]["name"] = "Changed elsewhere"
        write_json(Handler.data_path, updated)
        self.page.locator("#puzzle-text").fill("7k/P7/8/8/8/8/8/7K w - - 0 1")
        self.page.locator("#puzzle-import-form button").click()
        self.page.get_by_text("Data changed in another tab.", exact=False).wait_for()
        self.assertEqual(self.page.locator("#puzzle-text").input_value(), "7k/P7/8/8/8/8/8/7K w - - 0 1")
        self.assertNotIn("puzzles", self.saved_data()["sets"][0])

    def test_add_puzzle_modal_keeps_scroll_and_protects_unsaved_input(self):
        self.page.set_viewport_size({"width": 1365, "height": 900})
        button = self.page.locator(".open-puzzle")
        button.scroll_into_view_if_needed()
        scroll = self.page.evaluate("window.scrollY")
        button.click()
        modal = self.page.locator("#puzzle-dialog")
        self.assertTrue(modal.evaluate("(dialog) => dialog.open"))
        self.assertTrue(self.page.locator("#puzzle-text").evaluate("(input) => document.activeElement === input"))
        self.assertAlmostEqual(self.page.evaluate("window.scrollY"), scroll, delta=2)
        bounds = modal.bounding_box()
        self.assertEqual(bounds["width"], 680)
        self.assertGreater(bounds["x"], 0)
        self.assertGreater(bounds["y"], 0)
        self.assertLess(bounds["height"], 900)
        self.assertLessEqual(bounds["y"] + bounds["height"], self.page.viewport_size["height"])
        self.page.locator("#puzzle-text").fill("unfinished")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.keyboard.press("Escape")
        self.assertTrue(modal.evaluate("(dialog) => dialog.open"))
        self.assertEqual(self.page.locator("#puzzle-text").input_value(), "unfinished")
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.keyboard.press("Escape")
        self.assertFalse(modal.evaluate("(dialog) => dialog.open"))
        self.assertEqual(self.page.locator("#puzzle-text").input_value(), "")
        self.assertTrue(button.evaluate("(item) => document.activeElement === item"))
        self.assertNotIn("puzzles", self.saved_data()["sets"][0])

    def test_add_puzzle_requires_stopping_timer(self):
        self.page.locator(".timer-button").click()
        self.page.locator(".open-puzzle").click()
        self.assertIn("Stop the exercise timer", self.page.locator("#notice").inner_text())
        self.assertFalse(self.page.locator("#puzzle-dialog").evaluate("(dialog) => dialog.open"))
        self.assertEqual(self.page.locator(".timer-button").inner_text(), "Stop")
        self.page.locator(".timer-button").click()

    def test_add_puzzle_modal_fits_mobile_viewport(self):
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.locator(".open-puzzle").click()
        modal = self.page.locator("#puzzle-dialog")
        self.assertTrue(modal.evaluate("(dialog) => dialog.open"))
        bounds = modal.bounding_box()
        self.assertGreaterEqual(bounds["x"], 0)
        self.assertLessEqual(bounds["x"] + bounds["width"], 390)
        self.assertGreaterEqual(bounds["y"], 0)
        self.assertLessEqual(bounds["y"] + bounds["height"], 844)
        self.assertTrue(self.page.locator("#puzzle-text").is_visible())
        self.page.set_viewport_size({"width": 320, "height": 480})
        bounds = modal.bounding_box()
        self.assertLessEqual(bounds["x"] + bounds["width"], 320)
        self.assertLessEqual(bounds["y"] + bounds["height"], 480)
        self.assertLessEqual(modal.evaluate("(el) => el.scrollWidth - el.clientWidth"), 1)
        self.page.locator("#puzzle-import-form button").scroll_into_view_if_needed()
        self.assertTrue(self.page.locator("#puzzle-import-form button").is_visible())
        self.page.keyboard.press("Escape")
        self.assertFalse(modal.evaluate("(dialog) => dialog.open"))

    def test_open_puzzle_timer_stops_on_legal_move(self):
        fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        self.data["sets"][0]["puzzles"] = {"1": fen}
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.clock.install()
        self.page.locator(".open-puzzle").click()
        self.assertTrue(self.page.locator("#puzzle-dialog").evaluate("(dialog) => dialog.open"))
        self.page.get_by_text("White to move", exact=True).wait_for()
        self.page.locator("#puzzle-timer").click()
        self.assertEqual(self.page.locator("#puzzle-remaining").inner_text(), "5:00 left")
        self.page.clock.run_for(10000)
        self.assertEqual(self.page.locator("#puzzle-remaining").inner_text(), "4:50 left")
        self.page.locator('#puzzle-board [data-square="e2"]').click()
        self.page.locator('#puzzle-board [data-square="e5"]').click()
        self.assertEqual(self.page.locator("#puzzle-timer").inner_text(), "Stop")
        self.page.locator("#puzzle-close").click()
        self.assertTrue(self.page.locator("#puzzle-notice").is_visible())
        self.assertIn("Stop the exercise timer", self.page.locator("#puzzle-notice").inner_text())
        self.page.locator('#puzzle-board [data-square="e2"]').click()
        self.page.locator('#puzzle-board [data-square="e4"]').click()
        self.page.get_by_text("Moves: 1. e4", exact=True).wait_for()
        self.assertEqual(self.page.locator("#puzzle-timer").inner_text(), "Start")
        self.assertTrue(self.page.locator("#puzzle-notice").is_hidden())
        self.assertEqual(self.page.locator('[data-field="seconds"]').input_value(), "10")
        self.assertEqual(self.page.locator('[data-field="result"]').input_value(), "")
        self.page.clock.run_for(5000)
        self.assertEqual(self.page.locator('[data-field="seconds"]').input_value(), "10")
        self.page.locator("#puzzle-close").click()
        self.page.locator("#save-exercises").click()
        self.page.get_by_text("Exercises saved locally.", exact=False).wait_for()
        self.assertEqual(self.saved_data()["sets"][0]["exercises"][0]["seconds"], 10)

    def test_open_puzzle_timer_and_board_fit_mobile(self):
        self.data["sets"][0]["puzzles"] = {"1": "7k/P7/8/8/8/8/8/7K w - - 0 1"}
        write_json(Handler.data_path, self.data)
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator(".open-puzzle").click()
        self.page.get_by_text("White to move", exact=True).wait_for()
        timer = self.page.locator("#puzzle-timer").bounding_box()
        board = self.page.locator("#puzzle-board").bounding_box()
        self.assertLess(timer["y"], board["y"])
        self.assertGreaterEqual(timer["y"], 0)
        self.assertLessEqual(timer["y"] + timer["height"], 844)
        self.assertLessEqual(board["x"] + board["width"], 390)

    def test_puzzle_practice_and_editor_fit_side_by_side_on_desktop(self):
        self.data["sets"][0]["puzzles"] = {"1": chess.STARTING_FEN}
        write_json(Handler.data_path, self.data)
        self.page.set_viewport_size({"width": 1365, "height": 768})
        self.page.reload()
        self.page.locator(".open-puzzle").click()
        self.page.locator("#puzzle-board button").first.wait_for()
        board = self.page.locator("#puzzle-board .explorer-board").bounding_box()
        session = self.page.locator("#puzzle-session").bounding_box()
        dialog = self.page.locator("#puzzle-dialog").bounding_box()
        self.assertEqual(dialog["width"], 1200)
        self.assertGreater(dialog["x"], 0)
        self.assertGreater(dialog["y"], 0)
        self.assertTrue(self.page.locator("#puzzle-history").is_hidden())
        score = self.page.locator("#puzzle-result").bounding_box()
        check = self.page.get_by_role("button", name="Check Solution").bounding_box()
        self.assertEqual((check["width"], check["height"]), (score["width"], score["height"]))
        self.assertEqual(check["y"], score["y"])
        self.assertEqual(check["y"], self.page.locator("#puzzle-save").bounding_box()["y"])
        self.assertLess(self.page.locator("#puzzle-save").bounding_box()["x"], self.page.locator("#puzzle-save-next").bounding_box()["x"])
        self.assertEqual(check["y"], self.page.locator("#puzzle-save-next").bounding_box()["y"])
        button = self.page.locator("#puzzle-reveal")
        text_fits = """(button) => {
            const range = document.createRange();
            range.selectNodeContents(button);
            const lines = [...range.getClientRects()], box = button.getBoundingClientRect();
            return lines.length === 1 && lines[0].left >= box.left && lines[0].right <= box.right &&
              lines[0].top >= box.top && lines[0].bottom <= box.bottom;
        }"""
        self.assertTrue(button.evaluate(text_fits))
        button.evaluate("(button) => { button.style.fontSize = '20px'; }")
        self.assertTrue(button.evaluate(text_fits))
        self.page.set_viewport_size({"width": 320, "height": 844})
        self.assertTrue(button.evaluate(text_fits))
        self.assertLessEqual(self.page.locator("#puzzle-dialog").evaluate("(el) => el.scrollWidth - el.clientWidth"), 1)
        button.evaluate("(button) => { button.style.fontSize = ''; }")
        self.page.set_viewport_size({"width": 1365, "height": 768})
        self.assertGreater(board["width"], 450)
        self.assertGreaterEqual(session["x"], board["x"] + board["width"])
        self.assertLessEqual(session["y"] + session["height"], dialog["y"] + dialog["height"])
        self.assertLessEqual(self.page.locator("#puzzle-dialog").evaluate("(el) => el.scrollHeight - el.clientHeight"), 1)
        self.page.set_viewport_size({"width": 1024, "height": 768})
        self.assertLessEqual(self.page.locator("#puzzle-dialog").evaluate("(el) => el.scrollHeight - el.clientHeight"), 1)
        self.page.locator("#puzzle-close").click()
        self.page.locator(".edit-puzzle").click()
        self.page.locator("#puzzle-board button").first.wait_for()
        board = self.page.locator("#puzzle-board .explorer-board").bounding_box()
        editor = self.page.locator("#puzzle-import").bounding_box()
        save = self.page.locator("#puzzle-solutions-form button").bounding_box()
        dialog = self.page.locator("#puzzle-dialog").bounding_box()
        self.assertEqual(dialog["width"], 992)
        self.assertGreater(dialog["x"], 0)
        self.assertGreater(dialog["y"], 0)
        self.assertTrue(self.page.locator("#puzzle-import-details h4").is_visible())
        self.assertTrue(self.page.locator("#puzzle-solutions h4").is_visible())
        self.assertTrue(self.page.locator("#puzzle-text").is_visible())
        self.assertTrue(self.page.locator("#puzzle-lines").is_visible())
        self.assertEqual(self.page.locator("#puzzle-import-details summary, #puzzle-solutions summary").count(), 0)
        self.assertGreaterEqual(editor["x"], board["x"] + board["width"])
        self.assertLessEqual(save["y"] + save["height"], dialog["y"] + dialog["height"])
        self.assertLessEqual(self.page.locator("#puzzle-dialog").evaluate("(el) => el.scrollHeight - el.clientHeight"), 1)
        self.page.set_viewport_size({"width": 1365, "height": 768})
        self.assertLessEqual(self.page.locator("#puzzle-dialog").evaluate("(el) => el.scrollHeight - el.clientHeight"), 1)
        self.page.set_viewport_size({"width": 320, "height": 844})
        self.assertLessEqual(self.page.locator("#puzzle-dialog").evaluate("(el) => el.scrollWidth - el.clientWidth"), 1)
        self.page.locator("#puzzle-lines").scroll_into_view_if_needed()
        self.assertTrue(self.page.locator("#puzzle-lines").is_visible())

    def test_puzzle_popup_shows_expiry_and_timer_errors(self):
        self.data["sets"][0]["puzzles"] = {"1": "7k/P7/8/8/8/8/8/7K w - - 0 1"}
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.clock.install()
        self.page.locator('[data-field="seconds"]').fill("299")
        self.page.locator(".open-puzzle").click()
        self.page.get_by_text("White to move", exact=True).wait_for()
        self.page.locator("#puzzle-timer").click()
        self.page.clock.run_for(1000)
        self.assertEqual(self.page.locator("#puzzle-remaining").inner_text(), "0:00 - Time up")
        self.assertIn("Time is up", self.page.locator("#puzzle-notice").inner_text())
        self.page.locator("#puzzle-timer").click()
        self.assertIn("has reached the puzzle limit", self.page.locator("#puzzle-notice").inner_text())
        self.assertEqual(self.page.locator("#puzzle-timer").inner_text(), "Start")
        self.page.locator("#puzzle-close").click()
        self.assertEqual(self.page.locator('[data-field="seconds"]').input_value(), "300")

    def test_puzzle_position_can_be_removed_without_losing_exercise_records(self):
        self.page.locator(".open-puzzle").click()
        self.page.locator("#puzzle-text").fill("7k/P7/8/8/8/8/8/7K w - - 0 1")
        self.page.locator("#puzzle-import-form button").click()
        self.page.get_by_text("Position saved. Check the board and side to move.").wait_for()
        self.page.locator("#puzzle-close").click()
        self.page.locator(".open-puzzle").click()
        self.page.locator("#puzzle-timer").click()
        self.page.locator("#puzzle-timer").click()
        self.page.locator("#puzzle-close").click()
        self.page.locator(".edit-puzzle").click()
        self.assertTrue(self.page.locator("#puzzle-import").is_visible())
        self.assertTrue(self.page.locator("#puzzle-timer").is_hidden())
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#puzzle-remove").click()
        self.page.get_by_text("Position removed.", exact=True).wait_for()
        self.assertLess(self.page.locator("#puzzle-dialog").bounding_box()["width"], self.page.viewport_size["width"])
        self.assertEqual(self.saved_data()["sets"][0]["puzzles"], {})
        self.assertEqual(self.saved_data()["sets"][0]["exercises"], self.data["sets"][0]["exercises"])
        self.assertEqual(self.page.locator(".open-puzzle").inner_text(), "Add")
        self.assertTrue(self.page.locator(".edit-puzzle").is_hidden())

    def test_edit_position_is_separate_from_puzzle_practice(self):
        original = "7k/P7/8/8/8/8/8/7K w - - 0 1"
        replacement = "7k/p7/8/8/8/8/8/K7 b - - 0 1"
        self.data["sets"][0]["puzzles"] = {"1": original}
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator(".open-puzzle").click()
        self.page.get_by_text("White to move", exact=True).wait_for()
        self.assertTrue(self.page.locator("#puzzle-import").is_hidden())
        self.assertTrue(self.page.locator("#puzzle-timer").is_visible())
        self.page.locator("#puzzle-close").click()
        self.page.locator(".edit-puzzle").click()
        self.assertTrue(self.page.locator("#puzzle-text").is_visible())
        self.assertTrue(self.page.locator("#puzzle-remove").is_visible())
        self.assertTrue(self.page.locator("#puzzle-timer").is_hidden())
        self.page.locator("#puzzle-text").fill(replacement)
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#puzzle-import-form button").click()
        self.assertEqual(self.saved_data()["sets"][0]["puzzles"]["1"], original)
        self.assertEqual(self.page.locator("#puzzle-text").input_value(), replacement)
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#puzzle-import-form button").click()
        self.page.get_by_text("Position saved. Check the board and side to move.").wait_for()
        self.assertEqual(self.page.locator("#puzzle-turn").inner_text(), "Black to move")
        self.assertEqual(self.saved_data()["sets"][0]["puzzles"]["1"], replacement)
        self.page.locator("#puzzle-close").click()
        self.page.locator("#cycle-select").select_option("2")
        self.page.locator(".open-puzzle").click()
        self.page.get_by_text("Black to move", exact=True).wait_for()
        self.assertTrue(self.page.locator("#puzzle-import").is_hidden())

    def test_home_workspace_navigation_and_training_guards(self):
        self.page.locator("#home-workspace-button").click()
        self.assertTrue(self.page.locator("#home-workspace").is_visible())
        self.assertEqual(self.page.title(), "MollyChess")
        self.assertEqual(self.page.locator(".brand-title").inner_text(), "MollyChess")
        self.assertTrue(self.page.locator(".brand-mark").evaluate("(image) => image.complete && image.naturalWidth > 0"))
        self.assertEqual(self.page.locator(".home-hero").count(), 0)
        self.assertEqual(self.page.locator('link[rel="icon"]').get_attribute("href"), "/favicon.ico")
        self.assertEqual(self.page.locator("#setup .intro").count(), 0)
        self.assertFalse(self.page.locator("#backup-button").is_visible())
        self.assertIn("0 / 1 scored", self.page.locator("#home-training-status").inner_text())
        self.page.locator('[data-open-workspace="tracker"]').click()
        self.assertTrue(self.page.locator("#cycle-stats").is_visible())
        self.assertTrue(self.page.locator("#exercise-rows").is_visible())
        self.assertEqual(self.page.locator("#setup .intro").count(), 0)
        self.assertTrue(self.page.locator("#backup-button").is_visible())
        self.page.locator(".timer-button").click()
        self.page.locator("#home-workspace-button").click()
        self.assertTrue(self.page.locator("#tracker-workspace").is_visible())
        self.assertIn("Stop the exercise timer", self.page.locator("#notice").inner_text())
        self.page.locator(".timer-button").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#home-workspace-button").click()
        self.assertTrue(self.page.locator("#home-workspace").is_visible())
        self.page.locator('[data-open-workspace="analysis"]').click()
        self.assertTrue(self.page.locator("#game-analysis").is_visible())
        self.open_games()
        resource = self.page.locator(".analysis-resource")
        self.assertIn("3X3 METHOD", resource.inner_text())
        self.assertIn("GM Noel Studer", resource.inner_text())
        self.assertIn("How To Analyze Your Chess Games (the simple way)", resource.inner_text())
        self.assertEqual(resource.locator("a").get_attribute("href"), "https://www.youtube.com/watch?v=shma5hsckww")
        self.assertEqual(resource.locator("a").get_attribute("rel"), "noopener noreferrer")
        self.assertEqual(self.page.locator("#setup .intro").count(), 0)
        self.assertEqual(self.page.locator("#export-button").count(), 0)
        self.assertTrue(self.page.locator("#tactics-nav").is_hidden())
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.assertTrue(self.page.locator("#game-analysis").is_visible())
        self.assertEqual(self.page.locator("#analysis-workspace-button").get_attribute("aria-current"), "page")

    def test_cycle_planned_finish_previews_suggested_and_custom_targets(self):
        first = self.data["sets"][0]["cycles"][0]
        first["start"], first["finish"] = "2026-12-05", "2027-01-01"
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#cycle-select").select_option("2")
        self.page.locator('[data-tab="setup"]').click()
        start = self.page.locator("#cycle-start")
        target = self.page.locator("#cycle-target")
        finish = self.page.locator("#planned-finish")
        self.assertEqual(target.get_attribute("placeholder"), "Suggested: 14")
        self.assertEqual(finish.inner_text(), "—")
        start.fill("2027-01-02")
        self.assertEqual(finish.inner_text(), "2027-01-15")
        self.assertEqual(self.page.locator("#cycle-finish").input_value(), "")
        self.assertEqual(self.saved_data()["sets"][0]["cycles"][1]["start"], "")
        target.fill("7")
        self.assertEqual(finish.inner_text(), "2027-01-08")
        target.fill("0")
        self.assertEqual(finish.inner_text(), "—")
        target.fill("")
        start.fill("2028-02-20")
        self.assertEqual(finish.inner_text(), "2028-03-04")
        start.fill("")
        self.assertEqual(finish.inner_text(), "—")
        start.fill("2027-01-02")
        self.page.locator("#cycle-form button[type=submit]").click()
        self.page.get_by_text("Cycle saved.", exact=True).wait_for()
        self.assertEqual(finish.inner_text(), "2027-01-15")
        cycle = self.saved_data()["sets"][0]["cycles"][1]
        self.assertEqual((cycle["start"], cycle["targetDays"], cycle["finish"]), ("2027-01-02", None, ""))
        self.page.locator("#cycle-select").select_option("3")
        start.fill("2027-02-01")
        self.assertEqual(finish.inner_text(), "—")

    def test_tracker_tabs_separate_setup_and_analysis_and_guard_changes(self):
        self.assertTrue(self.page.locator("#cycle-stats").is_visible())
        self.assertTrue(self.page.locator(".woodpecker-subnav").is_visible())
        self.assertEqual(self.page.locator(".training-progress").count(), 0)
        self.assertEqual(self.page.locator("#cycle-stats .stat").first.get_attribute("title"), "Cycle 1: scored exercises")
        self.assertEqual(self.page.locator(".cycle-summary").count(), 0)
        self.page.select_option("#set-select", "recorded")
        self.page.wait_for_function("document.querySelector('#cycle-stats .stat strong').textContent === '1 / 1'")
        self.assertIn("1 / 1", self.page.locator("#cycle-stats .stat").first.inner_text())
        self.page.select_option("#cycle-select", "2")
        self.page.wait_for_function("document.querySelector('#cycle-stats .stat').title.includes('Cycle 2')")
        self.assertEqual(self.page.locator("#cycle-stats .stat").first.get_attribute("title"), "Cycle 2: scored exercises")
        self.assertIn("0 / 1", self.page.locator("#cycle-stats .stat").first.inner_text())
        self.page.select_option("#set-select", "empty")
        self.page.wait_for_function("document.querySelector('#cycle-stats .stat strong').textContent === '0 / 1' && document.querySelector('#cycle-select').value === '1'")
        self.page.select_option("#cycle-select", "1")
        self.assertTrue(self.page.locator("#exercise-rows").is_visible())
        for section in ("setup", "motifs"):
            self.assertFalse(self.page.locator(f"#{section}").is_visible())
        self.assertEqual(self.page.locator('[data-tab="sessions"], [data-tab="data"]').count(), 0)

        self.page.locator('[data-tab="setup"]').click()
        self.assertTrue(self.page.locator("#set-form").is_visible())
        self.assertTrue(self.page.locator("#cycle-form").is_visible())
        self.assertTrue(self.page.locator("#set-select").is_visible())
        self.page.locator("#cycle-target").fill("20")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator('[data-tab="training"]').click()
        self.assertTrue(self.page.locator("#setup").is_visible())
        self.assertEqual(self.page.locator("#cycle-target").input_value(), "20")
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator('[data-tab="training"]').click()
        self.assertTrue(self.page.locator("#training").is_visible())
        self.assertEqual(self.page.locator("#cycle-target").input_value(), "28")

        self.page.locator('[data-tab="motifs"]').click()
        self.assertTrue(self.page.locator("#motif-analysis-rows").is_visible())
        self.assertTrue(self.page.locator("#cycle-select").is_visible())
        self.page.locator('[data-tab="chess"]').click()
        self.assertTrue(self.page.locator("#comparison").is_visible())
        self.assertEqual(self.page.locator("#monthly-stats, #game-rows").count(), 0)
        self.assertFalse(self.page.locator("#motifs").is_visible())

    def test_exercise_save_reminder_and_timer_info(self):
        reminder = self.page.locator(".exercise-save-reminder")
        info = self.page.locator(".exercise-timer-info")
        self.assertTrue(reminder.is_visible())
        self.assertIn("Save exercises", reminder.inner_text())
        self.assertLess(reminder.bounding_box()["y"], self.page.locator("#exercise-rows").bounding_box()["y"])
        self.assertTrue(info.locator("p").is_hidden())
        info.locator("summary").focus()
        self.page.keyboard.press("Enter")
        self.assertTrue(info.locator("p").is_visible())
        self.assertIn("alarm sounds", info.locator("p").inner_text())
        self.page.set_viewport_size({"width": 320, "height": 844})
        panel = info.locator("p").bounding_box()
        self.assertGreaterEqual(panel["x"], 0)
        self.assertLessEqual(panel["x"] + panel["width"], 320)
        info.locator("summary").click()
        self.assertTrue(info.locator("p").is_hidden())
        self.page.locator('[aria-label="Exercise 1 result"]').select_option("1")
        self.page.locator("#save-exercises").click()
        self.page.get_by_text("Exercises saved locally.", exact=False).wait_for()
        self.assertEqual(self.saved_data()["sets"][0]["exercises"][0]["score"], 1)

    def test_training_overview_is_compact_and_responsive(self):
        training = self.data["sets"][0]
        training["last"] = 222
        training["name"] = "Easy (1–222)"
        original = list(training["exercises"])
        training["exercises"] = [
            {**exercise, "position": position,
             "score": 1 if exercise["cycle"] == 1 and position <= 184 else None,
             "maximum": 2 if exercise["cycle"] == 1 and position <= 184 else None,
             "seconds": 112 if exercise["cycle"] == 1 and position <= 184 else None}
            for exercise in original for position in range(1, 223)
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.set_viewport_size({"width": 1365, "height": 900})
        submenu = self.page.locator("#tactics-nav").bounding_box()
        topbar = self.page.locator(".topbar").bounding_box()
        self.assertAlmostEqual(submenu["y"], topbar["y"] + topbar["height"], delta=1)
        stats = self.page.locator("#cycle-stats").bounding_box()
        selectors = self.page.locator(".tracker-selectors").bounding_box()
        backup = self.page.locator("#backup-button").bounding_box()
        exercise_log = self.page.locator(".exercise-card").bounding_box()
        self.assertNotIn("Enter each solve directly here", self.page.locator(".exercise-card").inner_text())
        self.assertTrue(self.page.locator("#set-select").evaluate("""(select) => {
            const style = getComputedStyle(select), canvas = document.createElement('canvas');
            const context = canvas.getContext('2d');
            context.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
            return select.clientWidth >= context.measureText(select.selectedOptions[0].textContent).width + 20;
        }"""))
        self.assertGreaterEqual(stats["x"], selectors["x"] + selectors["width"])
        self.assertLessEqual(stats["x"] + stats["width"], backup["x"])
        self.assertLessEqual(stats["y"] + stats["height"], exercise_log["y"])
        self.assertLessEqual(stats["height"], 42)
        self.assertAlmostEqual(stats["y"] + stats["height"] / 2, backup["y"] + backup["height"] / 2, delta=1)
        self.assertAlmostEqual(selectors["y"] + selectors["height"] / 2, backup["y"] + backup["height"] / 2, delta=1)
        self.assertEqual(self.page.locator(".tracker-selectors label").first.evaluate(
            "(label) => getComputedStyle(label).flexDirection"), "row")
        stat_boxes = [item.bounding_box() for item in self.page.locator("#cycle-stats .stat").all()]
        self.assertEqual(len({round(box["y"]) for box in stat_boxes}), 1)
        self.assertLessEqual(stats["width"] - (stat_boxes[-1]["x"] + stat_boxes[-1]["width"] - stat_boxes[0]["x"]), 27)
        self.assertEqual(self.page.locator("#cycle-stats .stat").nth(2).get_attribute("title"), "0 / 184 solved")
        for width in (1280, 1024, 390, 320):
            self.page.set_viewport_size({"width": width, "height": 844})
            stats = self.page.locator("#cycle-stats").bounding_box()
            self.assertLessEqual(stats["x"] + stats["width"], width)
            selectors = self.page.locator(".tracker-selectors").bounding_box()
            self.assertGreaterEqual(stats["y"], selectors["y"] + selectors["height"])
            self.assertEqual(self.page.locator("#cycle-stats .stat").count(), 4)
            self.assertLessEqual(self.page.locator(".tracker-toolbar").evaluate("(el) => el.scrollWidth - el.clientWidth"), 1)
            if width >= 390:
                self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"),
                                     self.page.evaluate("document.documentElement.clientWidth"))

    def test_set_selector_resizes_for_selected_name_and_long_names_fit_screen(self):
        self.data["sets"][0]["name"] = "Easy"
        self.data["sets"][1]["name"] = "A much longer set name for tactical training"
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.set_viewport_size({"width": 1920, "height": 900})
        select = self.page.locator("#set-select")
        short_width = select.bounding_box()["width"]
        select.select_option("recorded")
        self.page.wait_for_function("document.querySelector('#set-select').value === 'recorded' && !document.querySelector('#set-select').disabled")
        self.assertGreater(select.bounding_box()["width"], short_width)
        self.assertTrue(select.evaluate("""(element) => {
            const style = getComputedStyle(element), context = document.createElement('canvas').getContext('2d');
            context.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
            return element.clientWidth >= context.measureText(element.selectedOptions[0].textContent).width + 20;
        }"""))
        for width in (1365, 390, 320):
            self.page.set_viewport_size({"width": width, "height": 844})
            self.assertLessEqual(self.page.locator(".tracker-toolbar").evaluate("(el) => el.scrollWidth - el.clientWidth"), 1)
            box = select.bounding_box()
            self.assertLessEqual(box["x"] + box["width"], width)

    def test_hidden_weekly_plan_preserves_saved_data(self):
        self.data["weeklyPlans"] = {"2026-12-07": {
            "reviewsDone": 2, "reviewsTarget": 3, "reviewsStretch": 5,
            "studyDone": 1, "studyTarget": 5, "studyStretch": None}}
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#home-workspace-button").click()
        self.assertTrue(self.page.locator(".weekly-plan").is_hidden())
        self.page.locator("#tracker-workspace-button").click()
        with self.page.expect_download() as backup_event:
            self.page.locator("#backup-button").click()
        with open(backup_event.value.path(), encoding="utf-8") as file:
            self.assertEqual(json.load(file)["weeklyPlans"], self.data["weeklyPlans"])

    def test_navigation_order_and_brand_home_guard(self):
        nav = self.page.locator(".workspace-nav")
        self.assertEqual(nav.locator(".workspace-link:not(.settings-link)").all_inner_texts(),
                         ["Home", "Tactics", "Openings", "Analysis", "Journal"])
        self.page.locator('[aria-label="Exercise 1 result"]').select_option("1")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#home-brand").click()
        self.assertTrue(self.page.locator("#tracker-workspace").is_visible())
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#home-brand").click()
        self.assertTrue(self.page.locator("#home-workspace").is_visible())
        self.page.get_by_role("button", name="Settings", exact=True).click()
        self.assertTrue(self.page.locator("#settings-workspace").is_visible())

    def test_restore_button_confirms_and_allows_retrying_the_same_file(self):
        with self.page.expect_download() as backup_event:
            self.page.locator("#backup-button").click()
        backup = backup_event.value.path()
        self.page.locator('[aria-label="Exercise 1 result"]').select_option("1")
        self.page.locator("#save-exercises").click()
        self.page.get_by_text("Exercises saved locally.", exact=True).wait_for()
        with self.page.expect_file_chooser() as chooser:
            self.page.locator("#restore-button").click()
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        chooser.value.set_files(backup)
        self.assertEqual(self.saved_data()["sets"][0]["exercises"][0]["score"], 1)
        with self.page.expect_file_chooser() as chooser:
            self.page.locator("#restore-button").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        chooser.value.set_files(backup)
        self.page.get_by_text("Backup restored.", exact=True).wait_for()
        self.assertIsNone(self.saved_data()["sets"][0]["exercises"][0]["score"])

    def test_home_without_banner_keeps_training_actions_responsive(self):
        self.page.locator("#home-workspace-button").click()
        for width, height in ((1365, 900), (390, 844)):
            with self.subTest(width=width):
                self.page.set_viewport_size({"width": width, "height": height})
                cards = self.page.locator(".home-grid").bounding_box()
                self.assertLess(cards["y"], height)
                self.assertTrue(self.page.locator(".home-cta").first.is_visible())
                self.assertTrue(self.page.locator('.home-card-link[data-open-workspace="tracker"]').is_visible())
                self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), width)

    def test_tracker_labels_and_stats_refresh_information(self):
        self.assertEqual(self.page.locator("#tactics-nav .tab").all_inner_texts(), ["Woodpecker", "Custom Puzzles"])
        self.assertEqual(self.page.locator(".woodpecker-subnav .tab").all_inner_texts(),
                         ["Training", "Sets & Cycles", "Motif Analysis", "Stats"])
        self.assertEqual(self.page.locator("#tracker-workspace > .tracker-toolbar h2").count(), 0)
        for tab in ("setup", "motifs", "chess"):
            self.page.locator(f'[data-tab="{tab}"]').click()
            self.assertEqual(self.page.locator(f"#{tab} > .section-title").count(), 0)
        info = self.page.locator(".chess-refresh-info")
        self.assertFalse(info.locator("p").is_visible())
        summary = info.get_by_label("About Chess.com stats")
        summary.focus()
        self.page.keyboard.press("Enter")
        self.assertTrue(info.locator("p").is_visible())
        self.assertIn("Your username is sent to Chess.com", info.inner_text())
        self.assertIn("30 days after cycle seven", info.inner_text())
        self.page.set_viewport_size({"width": 320, "height": 800})
        panel = info.locator("p").bounding_box()
        self.assertGreaterEqual(panel["x"], 0)
        self.assertLessEqual(panel["x"] + panel["width"], 320)
        self.page.keyboard.press("Enter")
        self.assertFalse(info.locator("p").is_visible())
        self.assertTrue(self.page.locator("#username").is_visible())
        self.assertTrue(self.page.locator("#chess-connect-form button").is_visible())

    def test_mobile_workspace_navigation_fits_viewport(self):
        self.page.set_viewport_size({"width": 390, "height": 844})
        for workspace in ("home", "analysis", "journal", "settings"):
            self.page.locator(f"#{workspace}-workspace-button").click()
            self.assertLessEqual(
                self.page.evaluate("document.documentElement.scrollWidth"),
                self.page.evaluate("window.innerWidth"),
            )
            self.assertGreaterEqual(
                self.page.locator("#home-workspace-button").bounding_box()["x"], 0
            )

    def test_cancel_then_delete_empty_set_preserves_other_records(self):
        labels = self.page.locator("#set-select option").all_text_contents()
        self.assertIn("2026-12-07", labels[0])
        self.assertIn("0 scored", labels[0])
        self.assertIn("2026-12-06", labels[1])
        self.assertIn("1 scored", labels[1])
        messages = self.confirm(False)
        self.assertIn("Set ID: empty", messages[0])
        self.assertIn("2026-12-07", messages[0])
        self.assertIn("0 scored and 0 timed", messages[0])
        self.assertEqual(self.saved_data(), self.data)

        self.confirm(True)
        self.page.wait_for_selector("#notice:not([hidden])")
        self.assertEqual(self.saved_data()["sets"], [self.data["sets"][1]])
        self.assertEqual(self.saved_data()["profiles"], self.data["profiles"])
        self.assertEqual(self.saved_data()["activeSetId"], "recorded")
        self.assertTrue(self.page.locator("#delete-set").is_disabled())
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.assertEqual(self.page.locator("#set-select").input_value(), "recorded")
        self.assertEqual(self.page.locator("#cycle-select").input_value(), "2")
        self.page.select_option("#cycle-select", "1")
        self.assertEqual(self.page.locator('[data-field="result"]').input_value(), "0")
        self.assertTrue(self.page.locator("#delete-set").is_disabled())

    def test_delete_recorded_set_only_after_confirmation(self):
        self.page.select_option("#set-select", "recorded")
        self.page.wait_for_function("document.querySelector('#set-select').disabled === false")
        self.page.select_option("#cycle-select", "3")
        messages = self.confirm(True)
        self.assertIn("Set ID: recorded", messages[0])
        self.assertIn("1 scored and 1 timed", messages[0])
        self.page.wait_for_function("document.querySelector('#set-select').value === 'empty'")
        self.assertEqual(self.page.locator("#cycle-select").input_value(), "1")
        self.assertEqual(self.saved_data()["sets"], [self.data["sets"][0]])
        self.assertEqual(self.saved_data()["profiles"], self.data["profiles"])

    def test_set_deletion_blocks_navigation_until_saved(self):
        self.page.evaluate("""() => {
            const originalFetch = window.fetch;
            window.fetch = (...args) => args[0] === "/api/data"
                ? new Promise(resolve => { window.releaseSetDeletion = () => resolve(originalFetch(...args)); })
                : originalFetch(...args);
        }""")
        self.confirm(True)
        self.page.wait_for_function("typeof window.releaseSetDeletion === 'function'")
        self.assertTrue(self.page.locator("#tracker-workspace").evaluate("(tracker) => tracker.inert"))
        self.page.locator("#home-workspace-button").click()
        self.assertTrue(self.page.locator("#tracker-workspace").is_visible())
        self.page.evaluate("window.releaseSetDeletion()")
        self.page.wait_for_function("!document.querySelector('#tracker-workspace').inert")
        self.assertEqual(self.saved_data()["sets"], [self.data["sets"][1]])

    def test_unsaved_exercise_cycle_and_timer_block_deletion(self):
        score = self.page.locator('[aria-label="Exercise 1 result"]')
        score.select_option("1")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator('[data-tab="setup"]').click()
        self.assertTrue(self.page.locator("#training").is_visible())
        self.assertEqual(score.input_value(), "1")
        score.select_option("")
        self.page.locator('[data-tab="setup"]').click()
        self.page.locator("#cycle-target").fill("20")
        self.page.locator("#delete-set").click()
        self.assertIn("Save or discard unsaved edits", self.page.locator("#notice").inner_text())
        self.page.locator("#cycle-target").fill("28")
        self.page.locator('[data-tab="training"]').click()
        self.page.locator(".timer-button").click()
        self.page.locator('[data-tab="setup"]').click()
        self.assertIn("Stop the exercise timer", self.page.locator("#notice").inner_text())
        self.assertTrue(self.page.locator("#training").is_visible())
        self.page.locator(".timer-button").click()
        self.assertEqual(self.saved_data(), self.data)

    def test_stale_write_does_not_delete_or_replace_newer_data(self):
        changed = copy.deepcopy(self.data)
        changed["sets"][1]["exercises"][0]["note"] = "newer data"
        write_json(Handler.data_path, changed)
        self.confirm(True)
        self.page.wait_for_function("document.querySelector('#notice').textContent.includes('another tab')")
        self.assertEqual(self.saved_data(), changed)
        self.assertEqual(self.page.locator("#set-select").input_value(), "empty")
        self.assertEqual(self.page.locator("#set-select option").count(), 2)
        self.assertTrue(self.page.locator("#delete-set").is_enabled())

    def test_motif_dropdown_is_compact_and_dismissible(self):
        self.data["interfaceTheme"] = "dark"
        selected = self.data["sets"][0]
        selected["last"] = 2
        selected["exercises"].extend({**exercise, "position": 2} for exercise in list(selected["exercises"]))
        selected["motifs"] = {"1": ["Fork"]}
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.set_viewport_size({"width": 1280, "height": 720})
        first = self.page.locator('#exercise-rows tr[data-position="1"]')
        trigger = first.get_by_role("button", name="Select motifs for exercise 1")
        row_height = first.bounding_box()["height"]
        self.assertNotIn("Fork", trigger.inner_text())
        trigger.click()
        menu = first.get_by_role("group", name="Motifs for exercise 1")
        self.assertTrue(menu.is_visible())
        self.assertEqual(trigger.get_attribute("aria-expanded"), "true")
        self.assertEqual(first.bounding_box()["height"], row_height)
        self.assertTrue(menu.get_by_label("Fork", exact=True).is_checked())
        menu.get_by_label("Pin", exact=True).check()
        self.page.wait_for_function("!document.querySelector('#tracker-workspace').inert")
        self.assertEqual(self.saved_data()["sets"][0]["motifs"]["1"], ["Fork", "Pin"])
        self.assertTrue(menu.is_visible())
        self.page.keyboard.press("Escape")
        self.assertTrue(menu.is_hidden())
        self.assertEqual(trigger.get_attribute("aria-expanded"), "false")
        self.assertTrue(trigger.evaluate("(el) => document.activeElement === el"))
        self.page.set_viewport_size({"width": 320, "height": 600})
        trigger.scroll_into_view_if_needed()
        trigger.click()
        bounds = menu.bounding_box()
        self.assertGreaterEqual(bounds["x"], 0)
        self.assertGreaterEqual(bounds["y"], 0)
        self.assertLessEqual(bounds["x"] + bounds["width"], 320)
        self.assertLessEqual(bounds["y"] + bounds["height"], 600)
        first.locator("xpath=ancestor::div[contains(@class, 'table-wrap')]").evaluate("(el) => { el.scrollLeft = 0; el.dispatchEvent(new Event('scroll')); }")
        self.assertTrue(menu.is_hidden())
        trigger.scroll_into_view_if_needed()
        trigger.click()
        self.assertTrue(menu.get_by_label("Pin", exact=True).is_checked())
        self.page.mouse.click(2, 2)
        self.assertTrue(menu.is_hidden())
        self.assertEqual(trigger.get_attribute("aria-expanded"), "false")

    def test_motifs_are_hidden_shared_and_analyzed_by_cycle(self):
        selected = self.data["sets"][0]
        selected["exercises"][0].update(score=0, maximum=2, note="Old free text")
        selected["exercises"][1].update(score=1, maximum=2, note="Later note")
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.select_option("#cycle-select", "1")
        picker = self.page.locator(".motif-picker")
        self.assertFalse(picker.locator(".motif-menu").evaluate("(el) => el.matches(':popover-open')"))
        self.assertFalse(self.page.locator("#motifs").is_visible())
        picker.locator(".motif-trigger").click()
        self.assertTrue(picker.locator('input[value="Old free text"]').is_checked())
        self.assertEqual(picker.locator('input[value="Later note"]').count(), 0)
        picker.locator('input[value="Old free text"]').uncheck()
        picker.locator('input[value="Fork"]').check()
        picker.locator('input[value="M3"]').check()
        picker.locator(".custom-motif").fill("Back rank")
        picker.locator(".add-motif").click()
        self.page.locator("#save-exercises").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent === 'Exercises saved locally.'")
        saved = self.saved_data()["sets"][0]
        self.assertEqual(saved["motifs"]["1"], ["Fork", "M3", "Back rank"])
        self.assertEqual(saved["exercises"][0]["note"], "Old free text")
        self.assertEqual(saved["exercises"][1]["note"], "Later note")
        self.assertFalse(self.page.locator(".motif-menu").evaluate("(el) => el.matches(':popover-open')"))
        self.page.select_option("#cycle-select", "2")
        picker = self.page.locator(".motif-picker")
        self.assertFalse(picker.locator(".motif-menu").evaluate("(el) => el.matches(':popover-open')"))
        picker.locator(".motif-trigger").click()
        for value in ("Fork", "M3", "Back rank"):
            self.assertTrue(picker.locator(f'input[value="{value}"]').is_checked())
        self.page.locator('[data-tab="motifs"]').click()
        rows = self.page.locator("#motif-analysis-rows tr").all_inner_texts()
        self.assertEqual(len(rows), 6)
        self.assertEqual(sum("Fork" in row and "0.0%" in row for row in rows), 2)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.assertFalse(self.page.locator(".motif-menu").evaluate("(el) => el.matches(':popover-open')"))
        self.assertFalse(self.page.locator("#motifs").is_visible())

    def test_discovered_check_is_merged_into_discovered_attack(self):
        self.data["sets"][0]["motifs"] = {"1": ["Discovered Check", "Discovered Attack"]}
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator(".motif-trigger").click()
        self.assertEqual(self.page.locator('.motif-options input[value="Discovered Check"]').count(), 0)
        self.assertTrue(self.page.locator('.motif-options input[value="Discovered Attack"]').is_checked())

    def test_autosaved_motif_does_not_block_next_puzzle(self):
        training = self.data["sets"][0]
        training["last"] = 2
        training["puzzles"] = {"1": chess.STARTING_FEN, "2": chess.STARTING_FEN}
        training["exercises"].extend({**exercise, "position": 2} for exercise in list(training["exercises"]))
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator('[aria-label="Open puzzle 1"]').click()
        self.page.locator("#puzzle-board button").first.wait_for()
        self.page.locator("#puzzle-result").select_option("1")
        self.page.locator("#puzzle-save-next").click()
        self.page.locator("#puzzle-title").get_by_text("Exercise 2", exact=True).wait_for()
        self.page.locator("#puzzle-close").click()
        first = self.page.locator('#exercise-rows tr[data-position="1"]')
        first.locator(".motif-trigger").click()
        first.locator('.motif-options input[value="Fork"]').check()
        first.get_by_text("Motifs saved.", exact=True).wait_for()
        self.assertEqual(self.saved_data()["sets"][0]["motifs"]["1"], ["Fork"])
        self.page.locator('[aria-label="Open puzzle 2"]').click()
        self.page.locator("#puzzle-board button").first.wait_for()
        self.page.locator("#puzzle-result").select_option("1")
        self.page.locator("#puzzle-save-next").click()
        self.page.get_by_text("Cycle complete.", exact=False).wait_for()
        exercise = next(item for item in self.saved_data()["sets"][0]["exercises"]
                        if item["cycle"] == 1 and item["position"] == 2)
        self.assertEqual(exercise["score"], 1)

    def test_motif_autosave_failure_can_retry_without_saving_exercise_drafts(self):
        self.page.locator('[aria-label="Exercise 1 result"]').select_option("1")
        self.page.locator(".motif-trigger").click()
        self.page.route("**/api/data", lambda route: route.fulfill(status=500, json={"error": "Storage unavailable"}), times=1)
        self.page.locator('.motif-options input[value="Fork"]').check()
        self.page.get_by_text("Could not save motifs: Storage unavailable", exact=True).wait_for()
        self.assertTrue(self.page.locator('.motif-options input[value="Fork"]').is_checked())
        self.assertEqual(self.saved_data(), self.data)
        self.assertEqual(self.page.locator('[aria-label="Exercise 1 result"]').input_value(), "1")
        self.page.locator(".retry-motifs").click()
        self.page.get_by_text("Motifs saved.", exact=True).wait_for()
        self.assertEqual(self.saved_data()["sets"][0]["motifs"]["1"], ["Fork"])
        self.assertIsNone(self.saved_data()["sets"][0]["exercises"][0]["score"])
        self.assertEqual(self.page.locator('[aria-label="Exercise 1 result"]').input_value(), "1")
        self.page.locator(".custom-motif").fill("Back rank")
        self.page.locator(".add-motif").click()
        self.page.wait_for_function("document.querySelector('.motif-save-status').textContent === 'Motifs saved.'")
        self.assertEqual(self.saved_data()["sets"][0]["motifs"]["1"], ["Fork", "Back rank"])
        self.page.locator('.motif-options input[value="Fork"]').uncheck()
        self.page.wait_for_function("document.querySelector('.motif-save-status').textContent === 'Motifs saved.'")
        self.assertEqual(self.saved_data()["sets"][0]["motifs"]["1"], ["Back rank"])

    def test_motif_autosave_preserves_external_changes_on_conflict(self):
        self.page.locator(".motif-trigger").click()
        newer = copy.deepcopy(self.data)
        newer["sets"][0]["exercises"][0]["note"] = "Updated elsewhere"
        write_json(Handler.data_path, newer)
        self.page.locator('.motif-options input[value="Fork"]').check()
        self.page.wait_for_function("document.querySelector('.motif-save-status').textContent.includes('another tab')")
        self.assertTrue(self.page.locator(".retry-motifs").is_visible())
        self.assertTrue(self.page.locator('.motif-options input[value="Fork"]').is_checked())
        self.assertEqual(self.saved_data(), newer)

    def test_motif_autosave_blocks_navigation_until_saved(self):
        self.page.evaluate("""() => {
            const originalFetch = window.fetch;
            window.fetch = (...args) => args[0] === "/api/data"
                ? new Promise(resolve => { window.releaseMotifSave = () => resolve(originalFetch(...args)); })
                : originalFetch(...args);
        }""")
        self.page.locator(".motif-trigger").click()
        self.page.locator('.motif-options input[value="Fork"]').check()
        self.page.wait_for_function("typeof window.releaseMotifSave === 'function'")
        self.assertTrue(self.page.locator("#tracker-workspace").evaluate("(el) => el.inert"))
        self.page.locator("#home-workspace-button").click()
        self.assertTrue(self.page.locator("#tracker-workspace").is_visible())
        self.page.evaluate("window.releaseMotifSave()")
        self.page.wait_for_function("!document.querySelector('#tracker-workspace').inert")
        self.assertEqual(self.saved_data()["sets"][0]["motifs"]["1"], ["Fork"])

    def test_motif_filters_and_score_sorting(self):
        selected = self.data["sets"][0]
        selected["last"] = 4
        selected["motifs"] = {"1": ["Fork"], "2": ["Pin"], "3": ["Sacrifice"], "4": ["Pin"]}
        selected["exercises"][0].update(score=1, maximum=2)
        selected["exercises"][1].update(score=2, maximum=2)
        for position, score, maximum in ((2, 0, 2), (3, 1, None), (4, 0, 2)):
            selected["exercises"].append({**selected["exercises"][0], "position": position,
                                          "score": score, "maximum": maximum})
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator('[data-tab="motifs"]').click()
        rows = self.page.locator("#motif-analysis-rows tr")
        self.page.locator("#motif-search").fill("fork")
        self.assertEqual(rows.count(), 2)
        self.page.locator("#motif-cycle").select_option("2")
        self.assertEqual(rows.count(), 1)
        self.assertIn("100.0%", rows.first.inner_text())
        self.assertEqual(rows.locator("progress").get_attribute("value"), "100")
        self.page.locator("#motif-search").fill("nothing")
        self.assertIn("No motifs match", rows.first.inner_text())
        self.page.locator("#motif-search").fill("")
        self.page.locator("#motif-cycle").select_option("all")
        self.page.locator("#motif-sort").select_option("score-low")
        self.assertIn("Fork", rows.first.inner_text())
        self.assertIn("0.0%", rows.first.inner_text())
        self.assertIn("Sacrifice", rows.last.inner_text())
        self.page.locator("#motif-sort").select_option("score-high")
        self.assertIn("Fork", rows.first.inner_text())
        self.assertIn("100.0%", rows.first.inner_text())
        self.assertIn("Pin", rows.last.inner_text())
        self.page.locator("#motif-sort").select_option("attempts")
        self.assertIn("Pin", rows.first.inner_text())
        self.assertIn("2", rows.first.locator("td").nth(2).inner_text())
        self.page.set_viewport_size({"width": 320, "height": 800})
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"), 320)

    def test_delete_review_requires_confirmation_and_preserves_other_data(self):
        reviews = [game_review("first", "Alice"), game_review("second", "Carol")]
        self.data["gameReviews"] = reviews
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.assertTrue(self.page.locator("#delete-review").is_disabled())
        self.select_review("first")
        self.open_study()
        self.page.locator('[data-field="whyPlayed"]').fill("Unsaved note")
        messages = []
        self.page.once("dialog", lambda dialog: (messages.append(dialog.message), dialog.dismiss()))
        self.page.locator("#delete-review").click()
        self.assertIn("Alice vs B", messages[0])
        self.assertIn("Review ID: first", messages[0])
        self.assertIn("Unsaved review notes", messages[0])
        self.assertEqual(self.saved_data(), self.data)
        self.assertEqual(self.page.locator('[data-field="whyPlayed"]').input_value(), "Unsaved note")

        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#delete-review").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent === 'Game review deleted.'")
        self.assertEqual(self.saved_data()["gameReviews"], [reviews[1]])
        self.assertEqual(self.saved_data()["sets"], self.data["sets"])
        self.assertEqual(self.saved_data()["profiles"], self.data["profiles"])
        self.assertEqual(self.page.locator("#analysis-select").input_value(), "")
        self.assertTrue(self.page.locator("#delete-review").is_disabled())
        self.page.reload()
        self.page.wait_for_selector("#analysis-select option[value='second']", state="attached")
        self.assertEqual(self.page.locator("#analysis-select option").count(), 2)
        self.select_review("second")
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#delete-review").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent === 'Game review deleted.'")
        self.assertEqual(self.saved_data()["gameReviews"], [])
        self.assertTrue(self.page.locator("#delete-review").is_disabled())

    def test_stale_review_deletion_preserves_review_and_unsaved_notes(self):
        self.data["gameReviews"] = [game_review("first", "Alice")]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("first")
        self.open_study()
        self.page.locator('[data-field="whyPlayed"]').fill("Unsaved note")
        changed = copy.deepcopy(self.data)
        changed["gameReviews"][0]["moves"][0]["whyPlayed"] = "Newer saved note"
        write_json(Handler.data_path, changed)
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#delete-review").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent.includes('another tab')")
        self.assertEqual(self.saved_data(), changed)
        self.assertEqual(self.page.locator("#analysis-select").input_value(), "first")
        self.assertEqual(self.page.locator('[data-field="whyPlayed"]').input_value(), "Unsaved note")
        self.assertTrue(self.page.locator("#delete-review").is_enabled())

    def test_delete_review_keeps_other_review_with_duplicate_id(self):
        reviews = [game_review("same", "Alice"), game_review("same", "Carol")]
        self.data["gameReviews"] = reviews
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("same")
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#delete-review").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent === 'Game review deleted.'")
        self.assertEqual(self.saved_data()["gameReviews"], [reviews[1]])

    def test_game_review_opening_links_persist_and_follow_deletions(self):
        self.data["gameReviews"] = [game_review("review", "Alice"), game_review("other", "Carol")]
        self.data["openings"] = [{"id": "colle", "name": "Colle", "color": "white", "lines": [
            {"id": "main", "name": "Main", "text": "d4", "notes": "",
             "moves": [{"uci": "d2d4", "san": "d4", "marked": False}]}]}]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.open_study()
        self.page.locator('[data-field="whyPlayed"]').fill("Unsaved observation")
        self.page.locator("#review-opening > summary").click()
        self.page.locator("#review-opening-select").select_option("colle")
        self.page.locator("#review-opening-line").select_option("main")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#openings-workspace-button").click()
        self.assertTrue(self.page.locator("#game-analysis").is_visible())

        self.page.route("**/api/data", lambda route: route.fulfill(status=500, json={"error": "Storage unavailable"}), times=1)
        self.page.locator("#review-opening-form button").click()
        self.page.get_by_text("Storage unavailable", exact=True).wait_for()
        self.assertNotIn("openingLink", self.saved_data()["gameReviews"][0])
        self.assertEqual(self.page.locator("#review-opening-line").input_value(), "main")
        self.page.locator("#review-opening-form button").click()
        self.page.get_by_text("Opening link saved.", exact=True).wait_for()
        self.assertEqual(self.saved_data()["gameReviews"][0]["openingLink"], {"openingId": "colle", "lineId": "main"})
        self.assertEqual(self.page.locator('[data-field="whyPlayed"]').input_value(), "Unsaved observation")
        self.page.locator("#save-review").click()
        self.page.get_by_text("Game review saved locally.", exact=True).wait_for()
        self.page.locator("#tracker-workspace-button").click()
        with self.page.expect_download() as backup_event:
            self.page.locator("#backup-button").click()
        self.page.locator("#openings-workspace-button").click()
        card = self.page.locator('#opening-list [data-opening-id="colle"]')
        self.assertIn("1 linked game", card.inner_text())
        card.locator('[data-opening-action="open-opening"]').click()
        view = self.page.locator("#opening-view")
        self.assertEqual(view.locator(".opening-view-heading .opening-linked-reviews").count(), 1)
        self.assertIn("Alice vs B · Main", view.locator(".opening-linked-reviews").inner_text())
        self.page.set_viewport_size({"width": 320, "height": 844})
        dropdown = view.locator(".opening-linked-reviews").bounding_box()
        self.assertGreaterEqual(dropdown["x"], 0)
        self.assertLessEqual(dropdown["x"] + dropdown["width"], 320)
        self.page.set_viewport_size({"width": 1280, "height": 720})
        view.locator(".opening-linked-reviews").select_option("review")
        self.assertEqual(self.page.locator("#analysis-select").input_value(), "review")
        self.page.locator("#review-opening > summary").click()
        self.assertEqual(self.page.locator("#review-opening-select").input_value(), "colle")
        self.assertEqual(self.page.locator("#review-opening-line").input_value(), "main")
        self.page.locator("#openings-workspace-button").click()
        card.locator('[data-opening-action="open-opening"]').click()
        view.get_by_label("Options for Main").click()
        messages = []
        self.page.once("dialog", lambda dialog: (messages.append(dialog.message), dialog.accept()))
        view.locator('[data-opening-action="delete"]').click()
        self.page.get_by_text("Opening line deleted.", exact=True).wait_for()
        self.assertIn("opening links will be kept", messages[0])
        self.assertEqual(self.saved_data()["gameReviews"][0]["openingLink"], {"openingId": "colle", "lineId": ""})
        self.assertIn("Alice vs B", view.locator(".opening-linked-reviews").inner_text())
        view.locator('[data-opening-action="back-to-openings"]').click()
        card.get_by_label("Options for Colle").click()
        self.page.once("dialog", lambda dialog: (messages.append(dialog.message), dialog.accept()))
        card.locator('[data-opening-action="delete-opening"]').click()
        self.page.get_by_text("Opening deleted.", exact=True).wait_for()
        self.assertIn("reviews will be kept", messages[1])
        reviews = self.saved_data()["gameReviews"]
        self.assertNotIn("openingLink", reviews[0])
        self.assertEqual(reviews[0]["moves"][0]["whyPlayed"], "Unsaved observation")
        self.assertEqual(reviews[1], self.data["gameReviews"][1])
        self.page.locator("#tracker-workspace-button").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#backup-file").set_input_files(backup_event.value.path())
        self.page.get_by_text("Backup restored.", exact=True).wait_for()
        self.assertEqual(self.saved_data()["gameReviews"][0]["openingLink"], {"openingId": "colle", "lineId": "main"})
        self.page.locator("#openings-workspace-button").click()
        card.locator('[data-opening-action="open-opening"]').click()
        self.assertIn("Alice vs B · Main", view.locator(".opening-linked-reviews").inner_text())

    def test_review_opening_link_can_be_changed_or_removed(self):
        review = game_review("review", "Alice")
        review["openingLink"] = {"lineId": "main", "openingId": "colle"}
        self.data["gameReviews"] = [review]
        self.data["openings"] = [
            {"id": "colle", "name": "Colle", "color": "white", "lines": [
                {"id": "main", "name": "Main", "text": "", "notes": "", "moves": []}]},
            {"id": "french", "name": "French", "color": "black", "lines": []},
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.locator("#review-opening > summary").click()
        self.page.locator("#review-opening-select").select_option("french")
        self.assertTrue(self.page.locator("#review-opening-line").is_enabled())
        self.assertEqual(self.page.locator("#review-opening-line").input_value(), "")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#openings-workspace-button").click()
        self.assertTrue(self.page.locator("#game-analysis").is_visible())
        self.page.locator("#review-opening-form button").click()
        self.page.get_by_text("Opening link saved.", exact=True).wait_for()
        self.assertEqual(self.saved_data()["gameReviews"][0]["openingLink"], {"openingId": "french", "lineId": ""})
        self.page.locator("#review-opening-select").select_option("")
        self.assertTrue(self.page.locator("#review-opening-line").is_disabled())
        self.page.locator("#review-opening-form button").click()
        self.page.wait_for_function("document.querySelector('.game-replay-opening').hidden")
        self.assertNotIn("openingLink", self.saved_data()["gameReviews"][0])
        self.page.locator("#openings-workspace-button").click()
        self.assertEqual(self.page.locator(".opening-linked-reviews").count(), 0)

    def test_review_opening_link_backup_validation(self):
        data = copy.deepcopy(self.data)
        data["gameReviews"] = [game_review("review", "Alice")]
        data["openings"] = [{"id": "opening", "name": "Colle", "color": "white", "lines": [
            {"id": "line", "name": "Main", "text": "", "notes": "", "moves": []}]}]
        validate = "(data) => { try { validateData(data); return 'valid'; } catch (error) { return error.message; } }"
        self.assertEqual(self.page.evaluate(validate, data), "valid")
        data["gameReviews"][0]["openingLink"] = {"openingId": "opening", "lineId": "line"}
        self.assertEqual(self.page.evaluate(validate, data), "valid")
        data["gameReviews"][0]["openingLink"]["lineId"] = "missing"
        self.assertEqual(self.page.evaluate(validate, data), "Backup contains invalid opening links.")
        data["gameReviews"][0]["openingLink"] = {"openingId": "missing", "lineId": ""}
        self.assertEqual(self.page.evaluate(validate, data), "Backup contains invalid opening links.")

    def test_journal_links_review_positions_and_preserves_backup(self):
        review = game_review("review", "Alice")
        review["pgn"] = "1. e4 e5 2. Nf3 Nc6 1-0"
        second = copy.deepcopy(review["moves"][0])
        second.update(ply=3, fen="rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2",
                      moveNumber=2, played="Nf3")
        review["moves"].append(second)
        self.data["gameReviews"] = [review]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#journal-workspace-button").click()
        self.assertIn("Your notebook is empty", self.page.locator("#journal-list").inner_text())
        self.page.locator("#journal-new").click()
        self.page.locator("#journal-title").fill("Bishops <and> knights")
        self.page.locator("#journal-source").fill("A chess book")
        self.page.locator("#journal-chapter").fill("Chapter 1")
        self.page.locator("#journal-sourceUrl").fill("https://example.com/book")
        self.page.locator("#journal-notes").fill("Compare **open diagonals** with secure outposts.")
        self.page.locator("#journal-cue").fill("Look at the pawn structure.")
        self.page.locator("#journal-save").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent === 'Journal note saved.'")
        self.assertTrue(self.page.locator("#journal-reading").is_visible())
        self.assertTrue(self.page.locator("#journal-reading-title").evaluate("(el) => document.activeElement === el"))
        self.assertEqual(self.page.locator("#journal-reading-title").inner_text(), "Bishops <and> knights")
        self.assertTrue(self.page.locator("#journal-reading-source").is_visible())
        self.assertEqual(self.page.locator("#journal-reading-source a").get_attribute("href"), "https://example.com/book")
        self.assertIn("A chess book · Chapter 1", self.page.locator("#journal-reading-source").inner_text())
        self.assertIn("Look at the pawn structure.", self.page.locator("#journal-reading-cue").inner_text())
        self.page.locator("#journal-edit").click()
        self.page.locator("#journal-cue").fill("Look at the pawn structure and open lines.")
        self.page.locator("#journal-save").click()
        self.page.wait_for_function("document.querySelector('#journal-save').disabled === false")
        self.assertEqual(len(self.saved_data()["journalNotes"]), 1)
        note = self.saved_data()["journalNotes"][0]
        self.assertEqual(note["title"], "Bishops <and> knights")
        self.assertEqual(note["source"], "A chess book")
        self.assertEqual(note["sourceUrl"], "https://example.com/book")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.open_study()
        self.page.locator('[data-position="next"]').click()
        self.page.locator(".review-study summary").first.click()
        self.page.locator("[data-study-add]").click()
        link = self.page.locator(".study-link")
        self.assertIn("Bishops <and> knights", link.inner_text())
        self.assertEqual(link.locator("and").count(), 0)
        self.assertIn("All journal notes are linked.", self.page.locator("#review-study-links").inner_text())
        link.locator("summary").click()
        link.locator(".markdown-body p").wait_for()
        self.assertIn("secure outposts", link.inner_text())
        self.assertEqual(link.locator(".markdown-body strong").inner_text(), "open diagonals")
        self.assertIn("Look at the pawn structure and open lines.", link.inner_text())
        link.locator('[data-study-field="outcome"]').select_option("missed")
        link.locator('[data-study-field="observation"]').fill("I overlooked the outpost.")
        self.page.locator('[data-position="previous"]').click()
        self.page.locator('[data-position="next"]').click()
        self.page.locator(".review-study summary").first.click()
        self.assertEqual(self.page.locator('[data-study-field="observation"]').input_value(), "I overlooked the outpost.")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#journal-workspace-button").click()
        self.assertTrue(self.page.locator("#game-analysis").is_visible())
        self.page.locator("#save-review").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent === 'Game review saved locally.'")
        self.assertEqual(self.saved_data()["gameReviews"][0]["moves"][1]["studyLinks"],
                         [{"noteId": note["id"], "outcome": "missed", "observation": "I overlooked the outpost."}])
        self.page.locator("#journal-workspace-button").click()
        self.page.locator("[data-journal-id]").click()
        self.page.locator("#journal-links-menu summary").click()
        self.assertIn("Missed opportunity", self.page.locator("#journal-history").inner_text())
        self.assertIn("I overlooked the outpost.", self.page.locator("#journal-history").inner_text())
        self.page.locator("#journal-history [data-review-id]").click()
        self.assertEqual(self.page.locator("#analysis-select").input_value(), "review")
        self.assertTrue(self.page.locator("#analysis-focus").is_visible())
        self.assertFalse(self.page.locator("#analysis-menu").evaluate("(menu) => menu.open"))
        self.assertIn("POSITION 2 OF 2", self.page.locator(".review-heading").inner_text())
        self.page.locator("#tracker-workspace-button").click()
        with self.page.expect_download() as backup_event:
            self.page.locator("#backup-button").click()
        with open(backup_event.value.path(), encoding="utf-8") as file:
            backup = json.load(file)
        self.assertEqual(backup["journalNotes"], [note])
        self.assertEqual(backup["gameReviews"][0]["moves"][1]["studyLinks"][0]["observation"], "I overlooked the outpost.")
        self.page.locator("#journal-workspace-button").click()
        self.page.locator("[data-journal-id]").click()
        self.page.locator("#journal-edit").click()
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#journal-delete").click()
        self.assertEqual(len(self.saved_data()["journalNotes"]), 1)
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#journal-delete").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent === 'Journal note deleted.'")
        self.assertTrue(self.page.locator("#journal-new").evaluate("(el) => document.activeElement === el"))
        self.assertEqual(self.saved_data()["journalNotes"], [])
        self.assertEqual(self.saved_data()["gameReviews"][0]["moves"][1]["studyLinks"], [])
        self.assertEqual(self.saved_data()["sets"], self.data["sets"])
        self.page.locator("#tracker-workspace-button").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#backup-file").set_input_files(backup_event.value.path())
        self.page.wait_for_function("document.querySelector('#notice').textContent === 'Backup restored.'")
        self.page.locator("#journal-workspace-button").click()
        self.page.locator("[data-journal-id]").click()
        self.page.locator("#journal-links-menu summary").click()
        self.assertIn("I overlooked the outpost.", self.page.locator("#journal-history").inner_text())
        self.page.locator("#journal-history [data-review-id]").click()
        self.page.locator(".review-study summary").first.click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("[data-study-remove]").click()
        self.page.locator("#save-review").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent === 'Game review saved locally.'")
        self.page.locator("#journal-workspace-button").click()
        self.page.locator("[data-journal-id]").click()
        self.page.locator("#journal-links-menu summary").click()
        self.assertIn("No linked positions yet.", self.page.locator("#journal-history").inner_text())
        self.assertEqual(self.saved_data()["journalNotes"], [note])

    def test_link_any_game_position_and_open_it_from_journal(self):
        self.data["gameReviews"] = [game_review("review", "Alice")]
        self.data["journalNotes"] = [
            {"id": "idea", "title": "The center", "source": "", "chapter": "",
             "notes": "Challenge the center.", "cue": ""}
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.locator('[data-game-index="2"]').click()
        self.page.locator("#game-replay-journal summary").click()
        self.page.locator("#replay-link-observation").fill("Black challenges the center.")
        self.page.locator("[data-replay-link-add]").click()
        self.page.get_by_text("Journal link saved.", exact=True).wait_for()
        position = self.saved_data()["gameReviews"][0]["positionLinks"][0]
        self.assertEqual(position["index"], 2)
        self.assertEqual(position["fen"], game_replay("1. e4 e5 1-0")["moves"][1]["fen"])
        self.assertEqual(position["links"][0]["observation"], "Black challenges the center.")
        self.assertIn("All journal notes are linked", self.page.locator("#replay-journal-links").inner_text())

        self.page.locator("#journal-workspace-button").click()
        self.page.locator('[data-journal-id="idea"]').click()
        self.page.locator("#journal-links-menu summary").click()
        self.assertIn("After 1... e5", self.page.locator("#journal-history").inner_text())
        self.page.locator("#journal-history [data-replay-index]").click()
        self.page.wait_for_function("document.querySelector('#game-replay-current')?.textContent.startsWith('After 1... e5')")
        self.page.locator("#game-replay-journal summary").click()
        self.assertIn("Black challenges the center.", self.page.locator("#replay-journal-links").inner_text())
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("[data-replay-link-remove]").click()
        self.page.get_by_text("Journal link removed.", exact=True).wait_for()
        self.assertEqual(self.saved_data()["gameReviews"][0]["positionLinks"], [])

    def test_link_from_journal_and_guard_unsaved_observation(self):
        self.data["gameReviews"] = [game_review("first", "Alice"), game_review("second", "Carol")]
        self.data["journalNotes"] = [
            {"id": "other", "title": "Other", "source": "", "chapter": "", "notes": "Other note", "cue": ""},
            {"id": "idea", "title": "Outposts", "source": "", "chapter": "", "notes": "Outposts", "cue": ""}
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#journal-workspace-button").click()
        self.page.locator('[data-journal-id="idea"]').click()
        self.page.locator("#journal-links-menu summary").click()
        self.page.locator("#journal-link-review").select_option("second")
        self.page.locator("[data-journal-link-game]").click()
        self.page.locator("#replay-link-note").wait_for()
        self.assertEqual(self.page.locator("#replay-link-note").input_value(), "idea")
        self.page.locator("#replay-link-observation").fill("Starting position note")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator('[data-game-index="1"]').click()
        self.assertEqual(self.page.locator("#replay-link-observation").input_value(), "Starting position note")
        self.page.locator("[data-replay-link-add]").click()
        self.page.get_by_text("Journal link saved.", exact=True).wait_for()
        position = self.saved_data()["gameReviews"][1]["positionLinks"][0]
        self.assertEqual((position["index"], position["label"]), (0, "Starting position"))
        self.assertEqual(position["links"][0]["noteId"], "idea")
        self.page.locator("#journal-workspace-button").click()
        self.page.locator('[data-journal-id="idea"]').click()
        self.page.locator("#journal-links-menu summary").click()
        self.page.locator("#journal-history [data-replay-index]").click()
        self.page.wait_for_function("document.querySelector('#game-replay-current')?.textContent === 'Starting position'")
        self.assertEqual(self.page.locator("#analysis-select").input_value(), "second")
        self.page.locator("#journal-workspace-button").click()
        self.page.locator('[data-journal-id="idea"]').click()
        self.page.locator("#journal-links-menu summary").click()
        self.page.locator("#journal-link-review").select_option("second")
        self.page.locator("[data-journal-link-game]").click()
        self.page.locator("#replay-link-note").wait_for()
        self.assertIn("already linked", self.page.locator("#replay-journal-links").inner_text())
        self.assertTrue(self.page.locator("[data-replay-link-add]").is_disabled())
        self.page.locator("#replay-link-note").select_option("other")
        self.assertTrue(self.page.locator("[data-replay-link-add]").is_enabled())

    def test_journal_link_without_saved_games_opens_game_selection(self):
        self.data["journalNotes"] = [
            {"id": "idea", "title": "Outposts", "source": "", "chapter": "", "notes": "Outposts", "cue": ""}
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#journal-workspace-button").click()
        self.page.locator('[data-journal-id="idea"]').click()
        self.page.locator("#journal-links-menu summary").click()
        self.page.locator("[data-journal-link-game]").click()
        self.assertTrue(self.page.locator("#analysis-menu").evaluate("(menu) => menu.open"))
        self.assertIn("Choose or analyse a game", self.page.locator("#notice").inner_text())

    def test_position_links_survive_conflicts_and_are_removed_with_note(self):
        self.data["gameReviews"] = [game_review("review", "Alice")]
        self.data["journalNotes"] = [
            {"id": "idea", "title": "Outposts", "source": "", "chapter": "", "notes": "Outposts", "cue": ""}
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.locator("#game-replay-journal summary").click()
        self.page.locator("#replay-link-observation").fill("Keep this observation")
        other = self.saved_data()
        other["activeUser"] = "elsewhere"
        write_json(Handler.data_path, other)
        self.page.locator("[data-replay-link-add]").click()
        self.page.wait_for_function("document.querySelector('#notice').className === 'error'")
        self.assertEqual(self.page.locator("#replay-link-observation").input_value(), "Keep this observation")
        self.assertNotIn("positionLinks", self.saved_data()["gameReviews"][0])

        self.page.reload()
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.locator("#game-replay-journal summary").click()
        self.page.locator("[data-replay-link-add]").click()
        self.page.get_by_text("Journal link saved.", exact=True).wait_for()
        self.page.locator("#journal-workspace-button").click()
        self.page.locator('[data-journal-id="idea"]').click()
        self.page.locator("#journal-edit").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#journal-delete").click()
        self.page.get_by_text("Journal note deleted.", exact=True).wait_for()
        self.assertEqual(self.saved_data()["gameReviews"][0]["positionLinks"], [])
        self.assertEqual(self.saved_data()["gameReviews"][0]["moves"][0]["whyPlayed"], "Saved note")

    def test_journal_unsaved_changes_and_conflicts_are_preserved(self):
        self.page.locator("#journal-workspace-button").click()
        self.page.locator("#journal-new").click()
        self.page.locator("#journal-title").fill("Outposts")
        self.page.locator("#journal-notes").fill("Look for protected squares.")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#journal-back").click()
        self.assertTrue(self.page.locator("#journal-editor").is_visible())
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#home-workspace-button").click()
        self.assertTrue(self.page.locator("#journal-workspace").is_visible())
        self.assertEqual(self.page.locator("#journal-notes").input_value(), "Look for protected squares.")
        changed = copy.deepcopy(self.data)
        changed["profiles"]["example"]["ratings"][0]["rating"] = 1200
        write_json(Handler.data_path, changed)
        self.page.locator("#journal-save").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent.includes('another tab')")
        self.assertEqual(self.saved_data(), changed)
        self.assertEqual(self.page.locator("#journal-title").input_value(), "Outposts")
        self.assertEqual(self.page.locator("#journal-notes").input_value(), "Look for protected squares.")
        self.assertTrue(self.page.locator("#journal-save").is_enabled())

    def test_journal_markdown_and_source_url_are_saved_and_rendered(self):
        markdown = "## Plan\n\n- **Knight** outpost\n- Open file\n\n<script>bad()</script>\n[unsafe](javascript:alert%281%29)"
        self.page.locator("#journal-workspace-button").click()
        self.page.locator("#journal-new").click()
        self.page.locator("#journal-title").fill("My plan")
        self.page.locator("#journal-notes").fill(markdown)
        self.page.locator("#journal-source").fill("Study material")
        self.page.locator("#journal-sourceUrl").fill("javascript:alert(1)")
        self.page.locator("#journal-save").click()
        self.assertIn("HTTP or HTTPS", self.page.locator("#notice").inner_text())
        self.assertEqual(self.saved_data().get("journalNotes", []), [])
        self.page.locator("#journal-sourceUrl").fill("https://example.com/study")
        self.page.locator("#journal-save").click()
        self.page.wait_for_function("document.querySelector('#journal-reading-notes ul li strong')")
        content = self.page.locator("#journal-reading-notes")
        self.assertEqual(content.locator("h2").inner_text(), "Plan")
        self.assertEqual(content.locator("ul > li").count(), 2)
        self.assertEqual(content.locator("strong").inner_text(), "Knight")
        self.assertEqual(content.locator("script").count(), 0)
        self.assertEqual(content.locator('a[href^="javascript:"]').count(), 0)
        source = self.page.locator("#journal-reading-source a")
        self.assertEqual(source.inner_text(), "Study material")
        self.assertEqual(source.get_attribute("href"), "https://example.com/study")
        self.assertEqual(source.get_attribute("rel"), "noopener noreferrer")
        note = self.saved_data()["journalNotes"][0]
        self.assertEqual(note["notes"], markdown)
        self.assertEqual(note["sourceUrl"], "https://example.com/study")
        self.page.locator("#journal-edit").click()
        self.assertEqual(self.page.locator("#journal-notes").input_value(), markdown)
        self.assertEqual(self.page.locator("#journal-sourceUrl").input_value(), "https://example.com/study")

    def test_journal_renders_saved_markdown_table(self):
        markdown = "| Cons | Pros |\n| --- | --- |\n| Reduced flexibility | Extra open files |\n| Vulnerable pawn | More control |"
        self.page.locator("#journal-workspace-button").click()
        self.page.locator("#journal-new").click()
        self.page.locator("#journal-title").fill("Pawn structure")
        self.page.locator("#journal-notes").fill(markdown)
        self.page.locator("#journal-save").click()
        table = self.page.locator("#journal-reading-notes table")
        table.wait_for()
        self.assertEqual(table.locator("th").all_inner_texts(), ["Cons", "Pros"])
        self.assertEqual(table.locator("tbody tr").count(), 2)
        self.assertEqual(table.locator("tbody tr").first.locator("td").all_inner_texts(),
                         ["Reduced flexibility", "Extra open files"])
        self.page.set_viewport_size({"width": 320, "height": 844})
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"),
                             self.page.evaluate("document.documentElement.clientWidth"))
        self.page.locator("#journal-edit").click()
        self.assertEqual(self.page.locator("#journal-notes").input_value(), markdown)

    def test_journal_ignores_late_markdown_response_after_switching_notes(self):
        self.data["journalNotes"] = [
            {"id": "first", "title": "First", "source": "", "chapter": "", "notes": "First note.", "cue": ""},
            {"id": "second", "title": "Second", "source": "", "chapter": "", "notes": "## Second note", "cue": ""},
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.evaluate("""() => {
            const original = window.fetch;
            window.fetch = (url, options) => {
                if (url === '/api/render-markdown' && JSON.parse(options.body).text === 'First note.') {
                    return new Promise((resolve) => {
                        window.releaseFirstMarkdown = () => resolve(new Response(JSON.stringify({html: '<p>Late first note</p>'}),
                            {status: 200, headers: {'Content-Type': 'application/json'}}));
                    });
                }
                return original(url, options);
            };
        }""")
        self.page.locator("#journal-workspace-button").click()
        self.page.locator('[data-journal-id="first"]').click()
        self.page.wait_for_function("typeof window.releaseFirstMarkdown === 'function'")
        self.page.locator("#journal-back").click()
        self.page.locator('[data-journal-id="second"]').click()
        self.page.wait_for_selector("#journal-reading-notes h2")
        self.page.evaluate("async () => { window.releaseFirstMarkdown(); await new Promise((resolve) => setTimeout(resolve, 0)); }")
        self.assertEqual(self.page.locator("#journal-reading-notes h2").inner_text(), "Second note")

    def test_journal_reports_markdown_render_failure(self):
        self.data["journalNotes"] = [
            {"id": "idea", "title": "Idea", "source": "", "chapter": "", "notes": "**Saved** note.", "cue": ""},
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.evaluate("""() => {
            const original = window.fetch;
            window.fetch = (url, options) => url === '/api/render-markdown'
                ? Promise.resolve(new Response(JSON.stringify({error: 'Renderer unavailable'}),
                    {status: 503, headers: {'Content-Type': 'application/json'}}))
                : original(url, options);
        }""")
        self.page.locator("#journal-workspace-button").click()
        self.page.locator('[data-journal-id="idea"]').click()
        self.page.wait_for_selector("#journal-reading-notes.error-text")
        self.assertIn("Unable to render Markdown: Renderer unavailable", self.page.locator("#journal-reading-notes").inner_text())
        self.assertIn("**Saved** note.", self.page.locator("#journal-reading-notes").inner_text())
        self.assertEqual(self.saved_data()["journalNotes"], self.data["journalNotes"])

    def test_journal_notebook_reads_saved_notes_and_guards_edits(self):
        self.data["journalNotes"] = [
            {"id": "idea", "title": "Outposts <centre>", "source": "", "chapter": "",
             "notes": "First idea.\nSecond idea.", "cue": ""},
            {"id": "other", "title": "Open files", "source": "My book", "chapter": "Two",
             "notes": "Use the open file.", "cue": "Look for rooks."},
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#journal-workspace-button").click()
        cards = self.page.locator(".journal-card")
        self.assertEqual(cards.count(), 2)
        self.assertIn("Outposts <centre>", cards.first.inner_text())
        self.assertEqual(cards.first.locator("centre").count(), 0)
        cards.first.click()
        self.page.wait_for_selector("#journal-reading-notes br", state="attached")
        self.assertEqual(self.page.locator("#journal-reading-notes").inner_text(), "First idea.\nSecond idea.")
        self.assertTrue(self.page.locator("#journal-reading-cue").is_hidden())
        self.assertTrue(self.page.locator("#journal-reading-source").is_hidden())
        self.assertTrue(self.page.locator("#journal-editor").is_hidden())
        self.page.locator("#journal-edit").click()
        self.page.locator("#journal-notes").fill("Unsaved change.")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#journal-back").click()
        self.assertEqual(self.page.locator("#journal-notes").input_value(), "Unsaved change.")
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#journal-back").click()
        self.page.locator('[data-journal-id="other"]').click()
        self.assertIn("Look for rooks.", self.page.locator("#journal-reading-cue").inner_text())
        self.assertIn("My book · Two", self.page.locator("#journal-reading-source").inner_text())
        self.assertEqual(self.saved_data()["journalNotes"], self.data["journalNotes"])

    def test_journal_text_fields_fit_saved_and_edited_content(self):
        long_note = "Look for outposts and open diagonals. " * 35
        long_cue = "\n".join(f"Consider candidate move {number}." for number in range(1, 10))
        self.data["journalNotes"] = [
            {"id": "long", "title": "Long note", "source": "", "chapter": "",
             "notes": long_note, "cue": long_cue},
            {"id": "short", "title": "Short note", "source": "", "chapter": "",
             "notes": "A short note.", "cue": ""},
        ]
        write_json(Handler.data_path, self.data)
        self.page.set_viewport_size({"width": 1200, "height": 900})
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#journal-workspace-button").click()
        self.page.locator('[data-journal-id="long"]').click()
        self.page.locator("#journal-edit").click()
        notes = self.page.locator("#journal-notes")
        cue = self.page.locator("#journal-cue")
        for field in (notes, cue):
            self.assertLessEqual(field.evaluate("(el) => el.scrollHeight - el.clientHeight"), 1)
            self.assertEqual(field.evaluate("(el) => getComputedStyle(el).fontWeight"), "400")
            self.assertGreaterEqual(field.evaluate("(el) => parseFloat(getComputedStyle(el).fontSize)"), 16)
        wide_height = notes.bounding_box()["height"]
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.wait_for_function(
            "document.querySelector('#journal-notes').scrollHeight <= document.querySelector('#journal-notes').clientHeight + 1")
        self.assertGreater(notes.bounding_box()["height"], wide_height)
        self.assertLessEqual(cue.evaluate("(el) => el.scrollHeight - el.clientHeight"), 1)
        self.page.locator("#journal-back").click()
        self.page.locator('[data-journal-id="short"]').click()
        self.page.locator("#journal-edit").click()
        short_height = notes.bounding_box()["height"]
        self.assertLess(short_height, wide_height)
        self.assertLessEqual(short_height, 120)
        notes.fill("\n".join(["New idea"] * 15))
        self.assertGreater(notes.bounding_box()["height"], short_height)
        self.assertLessEqual(notes.evaluate("(el) => el.scrollHeight - el.clientHeight"), 1)
        notes.fill("A short note.")
        self.assertAlmostEqual(notes.bounding_box()["height"], short_height, delta=1)
        self.page.locator("#journal-back").click()
        self.page.locator('[data-journal-id="long"]').click()
        self.page.locator("#journal-edit").click()
        self.page.locator("#home-workspace-button").click()
        self.page.locator("#journal-workspace-button").click()
        self.page.locator('[data-journal-id="long"]').click()
        self.page.locator("#journal-edit").click()
        self.assertEqual(notes.input_value(), long_note)
        self.assertLessEqual(notes.evaluate("(el) => el.scrollHeight - el.clientHeight"), 1)
        self.assertEqual(self.saved_data()["journalNotes"], self.data["journalNotes"])
        cue.click()
        scroll = self.page.evaluate("window.scrollY")
        cue.press("a")
        self.assertAlmostEqual(self.page.evaluate("window.scrollY"), scroll, delta=2)
        notes.fill("\n".join(["Middle of a long note"] * 100))
        notes.evaluate("""(el) => {
            el.focus({preventScroll: true});
            const middle = el.value.length / 2;
            el.setSelectionRange(middle, middle);
            const box = el.getBoundingClientRect();
            window.scrollTo({top: box.top + window.scrollY + box.height / 2 - 200, behavior: "instant"});
        }""")
        scroll = self.page.evaluate("window.scrollY")
        notes.press("a")
        self.assertAlmostEqual(self.page.evaluate("window.scrollY"), scroll, delta=2)

    def test_journal_backup_validation_accepts_older_data_and_rejects_bad_links(self):
        validate = "(data) => { try { validateData(data); return 'ok'; } catch (error) { return error.message; } }"
        self.assertEqual(self.page.evaluate(validate, self.data), "ok")
        data = copy.deepcopy(self.data)
        data["journalNotes"] = [{"id": "idea", "title": "Outposts", "source": "", "chapter": "",
                                 "notes": "Look for protected squares.", "cue": ""}]
        review = game_review("review", "A")
        review["moves"][0]["studyLinks"] = [{"noteId": "idea", "outcome": "applied", "observation": ""}]
        data["gameReviews"] = [review]
        self.assertEqual(self.page.evaluate(validate, data), "ok")
        data["journalNotes"][0]["sourceUrl"] = "javascript:alert(1)"
        self.assertIn("invalid journal notes", self.page.evaluate(validate, data))
        data["journalNotes"][0]["sourceUrl"] = "https://example.com/book"
        self.assertEqual(self.page.evaluate(validate, data), "ok")
        data["gameReviews"][0]["moves"][0]["studyLinks"][0]["noteId"] = "missing"
        self.assertIn("invalid journal links", self.page.evaluate(validate, data))
        data["gameReviews"][0]["moves"][0]["studyLinks"][0]["noteId"] = "idea"
        position = {"index": 0, "fen": chess.STARTING_FEN, "label": "Starting position",
                    "links": [{"noteId": "idea", "outcome": "unsure", "observation": ""}]}
        data["gameReviews"][0]["positionLinks"] = [position]
        self.assertEqual(self.page.evaluate(validate, data), "ok")
        data["gameReviews"][0]["positionLinks"].append(copy.deepcopy(position))
        self.assertIn("invalid journal links", self.page.evaluate(validate, data))
        data["gameReviews"][0]["positionLinks"].pop()
        position["links"][0]["noteId"] = "missing"
        self.assertIn("invalid journal links", self.page.evaluate(validate, data))
        position["links"][0]["noteId"] = "idea"
        data["journalNotes"].append(copy.deepcopy(data["journalNotes"][0]))
        self.assertIn("invalid journal notes", self.page.evaluate(validate, data))

    def test_full_game_replay_flags_moves_and_preserves_draft(self):
        review = game_review("review", "Alice")
        review["pgn"] = "1. e4 e5 2. Nf3 Nc6 3. Bc4 Nf6 1-0"
        board = chess.Board()
        selected = []
        for san in ("e4", "e5", "Nf3", "Nc6", "Bc4", "Nf6"):
            if board.turn == chess.WHITE:
                move = copy.deepcopy(review["moves"][0])
                move.update(ply=board.ply() + 1, fen=board.fen(),
                            moveNumber=board.fullmove_number, played=san)
                selected.append(move)
            board.push_san(san)
        review["moves"] = selected
        self.data["gameReviews"] = [review, {**game_review("zero", "Carol"), "moves": []}]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.set_viewport_size({"width": 1280, "height": 900})
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.wait_for_selector("#game-replay-moves")
        self.assertFalse(self.page.locator("#analysis-menu").evaluate("(menu) => menu.open"))
        self.assertTrue(self.page.locator("#analysis-focus").is_visible())
        self.assertEqual(self.page.evaluate("document.activeElement.id"), "analysis-focus-title")
        self.assertEqual(self.page.evaluate("window.scrollY"), 0)
        self.assertLess(self.page.locator("#game-replay-board").bounding_box()["y"], 900)
        self.page.wait_for_selector("#game-replay-board button[data-square]")
        self.assertEqual(self.page.locator("#game-replay-board button[data-square]").count(), 64)
        self.assertEqual(self.page.locator(".game-move.key-move").count(), 3)
        self.assertEqual(self.page.locator(".game-move-flag").all_text_contents(), ["1", "2", "3"])
        self.assertGreater(self.page.locator("#game-replay-board").bounding_box()["width"], 400)
        self.assertGreater(self.page.locator(".game-replay-panel").bounding_box()["x"],
                           self.page.locator("#game-replay-board").bounding_box()["x"])
        self.page.set_viewport_size({"width": 1366, "height": 768})
        self.page.evaluate("window.scrollTo(0, 0)")
        navigation = self.page.locator(".game-replay-navigation").bounding_box()
        self.assertLessEqual(navigation["y"] + navigation["height"], 768)
        self.page.set_viewport_size({"width": 1280, "height": 900})
        self.assertTrue(self.page.locator("#game-replay-first").is_disabled())
        self.page.keyboard.press("ArrowRight")
        self.assertIn("white pawn", self.page.locator('#game-replay-board [data-square="e4"]').get_attribute("aria-label"))
        self.assertIn("1. e4", self.page.locator("#game-replay-current").inner_text())
        self.page.keyboard.press("ArrowRight")
        self.assertIn("1... e5", self.page.locator("#game-replay-current").inner_text())
        self.page.keyboard.press("ArrowLeft")
        self.assertIn("1. e4", self.page.locator("#game-replay-current").inner_text())
        self.open_games()
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.page.wait_for_function("document.querySelector('.analysis-menu-panel').getBoundingClientRect().bottom <= window.innerHeight")
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"),
                             self.page.evaluate("document.documentElement.clientWidth"))
        self.page.set_viewport_size({"width": 1280, "height": 900})
        self.page.keyboard.press("ArrowRight")
        self.assertIn("1. e4", self.page.locator("#game-replay-current").inner_text())
        self.page.keyboard.press("Escape")
        self.assertFalse(self.page.locator("#analysis-menu").evaluate("(menu) => menu.open"))
        self.page.locator('[data-game-index="3"]').click()
        self.assertIn("2. Nf3", self.page.locator("#game-replay-current").inner_text())
        self.assertIn("white knight", self.page.locator('#game-replay-board [data-square="f3"]').get_attribute("aria-label"))
        self.page.keyboard.press("ArrowLeft")
        self.assertIn("1... e5", self.page.locator("#game-replay-current").inner_text())
        self.page.keyboard.press("ArrowRight")
        self.assertIn("2. Nf3", self.page.locator("#game-replay-current").inner_text())
        self.show_engine_results()
        self.page.get_by_role("button", name="Study this position").click()
        self.assertIn("POSITION 2 OF 3", self.page.locator(".review-heading").inner_text())
        self.page.locator('[data-field="whyPlayed"]').fill("Unsaved replay note")
        self.page.locator("[data-return-game]").click()
        self.assertIn("2. Nf3", self.page.locator("#game-replay-current").inner_text())
        self.show_engine_results()
        self.page.get_by_role("button", name="Study this position").click()
        self.assertEqual(self.page.locator('[data-field="whyPlayed"]').input_value(), "Unsaved replay note")
        self.page.locator("[data-return-game]").click()
        self.page.locator("#game-replay-last").click()
        self.assertIn("3... Nf6", self.page.locator("#game-replay-current").inner_text())
        self.assertTrue(self.page.locator("#game-replay-next").is_disabled())
        self.show_engine_results()
        self.page.locator('[data-open-study="0"]').click()
        self.page.locator("[data-return-game]").click()
        self.assertIn("3... Nf6", self.page.locator("#game-replay-current").inner_text())
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"),
                             self.page.evaluate("document.documentElement.clientWidth"))
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.select_review("zero")
        self.assertEqual(self.page.locator("#analysis-select").input_value(), "review")
        self.assertTrue(self.page.locator("#analysis-focus").is_visible())
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.select_review("zero")
        self.page.wait_for_selector("#game-replay-moves")
        self.show_engine_results()
        self.assertIn("No significant evaluation drops", self.page.locator(".game-review-highlights").inner_text())
        self.page.locator("#game-replay-next").click()
        self.assertIn("1. e4", self.page.locator("#game-replay-current").inner_text())

    def test_replay_move_list_follows_keyboard_and_formats_assessment(self):
        review = game_review("review", "Alice")
        review["pgn"] = "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O Be7 6. Re1 b5 7. Bb3 d6 8. c3 O-O 9. h3 Nb8 10. d4 Nbd7 1-0"
        review["moves"] = []
        review["assessments"] = game_assessments(review["pgn"])
        review["assessments"][0].update(rating="inaccuracy", best="d4", playedEvaluation="-30",
                                       bestEvaluation="+20", line="1. d4 d5", loss=50)
        self.data["gameReviews"] = [review]
        write_json(Handler.data_path, self.data)
        self.page.set_viewport_size({"width": 1280, "height": 900})
        self.page.reload()
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.wait_for_selector("#game-replay-board button[data-square]")
        self.page.evaluate("window.scrollTo(0, 0)")
        page_y = self.page.evaluate("window.scrollY")
        self.page.keyboard.press("ArrowRight")
        assessment = self.page.locator("#game-replay-assessment")
        move = self.page.locator('#game-replay-moves [data-game-index="1"]')
        for hidden in (assessment, move.locator(".move-rating"), self.page.locator(".game-review-highlights")):
            self.assertTrue(hidden.is_hidden())
        self.assertEqual(move.get_attribute("aria-label"), "1. e4")
        self.page.route("**/api/stream-position", lambda route: route.fulfill(
            content_type="application/x-ndjson", body='{"index":1,"depth":16,"cp":0,"mate":null,"line":"1. d4"}\n{"complete":true}\n'))
        self.page.locator("#replay-engine-toggle").check()
        self.assertTrue(move.locator(".move-rating").is_visible())
        self.assertEqual(move.get_attribute("aria-label"), "1. e4, Inaccuracy")
        self.assertIn("Reanalyse all moves", assessment.inner_text())
        self.assertIn("Inaccuracy", assessment.locator(".replay-assessment-heading").inner_text())
        self.assertIn("Played", assessment.locator(".replay-assessment-row").nth(0).inner_text())
        self.assertIn("e4", assessment.locator(".replay-assessment-row").nth(0).inner_text())
        self.assertIn("-0.30", assessment.locator(".replay-assessment-row").nth(0).inner_text())
        self.assertIn("d4", assessment.locator(".replay-assessment-row").nth(1).inner_text())
        self.assertIn("+0.20", assessment.locator(".replay-assessment-row").nth(1).inner_text())
        self.assertFalse(assessment.locator("details p").is_visible())
        assessment.locator("summary").click()
        self.assertEqual(assessment.locator("details p").inner_text(), "1. d4 d5")
        self.page.locator("#analysis-focus-title").focus()
        for _ in range(15):
            self.page.keyboard.press("ArrowRight")
        self.assertGreater(self.page.locator("#game-replay-moves").evaluate("(el) => el.scrollTop"), 0)
        self.assertTrue(self.page.evaluate("""() => {
            const list = document.querySelector('#game-replay-moves');
            const active = list.querySelector('[aria-current="step"]').getBoundingClientRect();
            const bounds = list.getBoundingClientRect();
            return active.top >= bounds.top && active.bottom <= bounds.bottom;
        }"""))
        self.assertEqual(self.page.evaluate("window.scrollY"), page_y)
        for _ in range(15):
            self.page.keyboard.press("ArrowLeft")
        self.assertEqual(self.page.locator("#game-replay-moves").evaluate("(el) => el.scrollTop"), 0)
        self.page.set_viewport_size({"width": 320, "height": 844})
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"),
                             self.page.evaluate("document.documentElement.clientWidth"))

    def test_live_engine_follows_board_and_stops_cleanly(self):
        review = game_review("review", "Alice")
        review["pgn"] = "1. e4 e5 2. Nf3 Nc6 1-0"
        review["assessments"] = game_assessments(review["pgn"])
        self.data["gameReviews"] = [review, game_review("other", "Carol")]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.wait_for_selector("#game-replay-board button[data-square]")
        self.page.evaluate("""() => {
            const originalFetch = window.fetch;
            window.engineCalls = [];
            window.fetch = (url, options) => {
              if (url !== '/api/stream-position') return originalFetch(url, options);
              const call = {payload: JSON.parse(options.body), aborted: false};
              window.engineCalls.push(call);
              const stream = new ReadableStream({start(controller) {
                call.stream = controller;
                options.signal.addEventListener('abort', () => {
                  call.aborted = true;
                  controller.error(new DOMException('Aborted', 'AbortError'));
                }, {once: true});
              }});
              return Promise.resolve(new Response(stream, {headers: {'Content-Type': 'application/x-ndjson'}}));
            };
        }""")
        toggle = self.page.get_by_role("switch", name="Engine")
        self.assertFalse(toggle.is_checked())
        self.page.keyboard.press("ArrowRight")
        self.assertEqual(self.page.evaluate("window.engineCalls.length"), 0)
        toggle.check()
        self.page.wait_for_function("window.engineCalls.length === 1")
        self.assertEqual(self.page.evaluate("window.engineCalls[0].payload.fen"),
                         game_replay(review["pgn"])["moves"][0]["fen"])
        self.page.evaluate("""() => window.engineCalls[0].stream.enqueue(new TextEncoder().encode(
            JSON.stringify({index: 1, depth: 12, cp: 30, mate: null, line: '1... c5'}) + '\\n'))""")
        self.page.wait_for_function("document.querySelector('#game-replay-live').textContent.includes('1... c5')")
        self.assertIn("Suggested line", self.page.locator("#game-replay-live").inner_text())
        self.page.keyboard.press("ArrowRight")
        self.page.wait_for_function("window.engineCalls.length === 2")
        self.assertTrue(self.page.evaluate("window.engineCalls[0].aborted"))
        self.assertEqual(self.page.evaluate("window.engineCalls[1].payload.fen"),
                         game_replay(review["pgn"])["moves"][1]["fen"])
        self.page.wait_for_function("document.querySelector('#game-replay-explore-status').textContent.includes('White to move')")
        self.page.locator('#game-replay-board [data-square="g1"]').click()
        self.page.locator('#game-replay-board [data-square="f3"]').click()
        self.page.wait_for_function("window.engineCalls.length === 3")
        self.assertTrue(self.page.evaluate("window.engineCalls[1].aborted"))
        self.assertEqual(self.page.evaluate("window.engineCalls[2].payload.moves"), ["g1f3"])
        toggle.uncheck()
        self.assertTrue(self.page.evaluate("window.engineCalls[2].aborted"))
        self.assertTrue(self.page.locator("#game-replay-live").is_hidden())
        self.page.locator('[data-replay-variation="reset"]').click()
        self.page.wait_for_function("document.querySelector('#game-replay-explore-status').textContent.includes('White to move')")
        self.assertEqual(self.page.evaluate("window.engineCalls.length"), 3)
        toggle.check()
        self.page.wait_for_function("window.engineCalls.length === 4")
        self.select_review("other")
        self.page.wait_for_selector("#replay-engine-toggle")
        self.assertTrue(self.page.evaluate("window.engineCalls[3].aborted"))
        toggle = self.page.get_by_role("switch", name="Engine")
        self.assertFalse(toggle.is_checked())
        self.page.wait_for_function("document.querySelector('#game-replay-explore-status').textContent.includes('White to move')")
        toggle.check()
        self.page.wait_for_function("window.engineCalls.length === 5")
        self.page.route("**/api/analyse-game", lambda route: route.fulfill(status=400, json={"error": "Test failure"}))
        self.page.locator("[data-assess-game]").click()
        self.page.wait_for_function("window.engineCalls[4].aborted && !document.querySelector('#analysis-review').inert")
        self.assertFalse(toggle.is_checked())
        toggle.check()
        self.page.wait_for_function("window.engineCalls.length === 6")
        self.page.locator("#home-workspace-button").click()
        self.assertTrue(self.page.evaluate("window.engineCalls[5].aborted"))

    def test_live_engine_loading_error_retry_and_finished_game(self):
        review = game_review("review", "Alice")
        review["pgn"] = "1. f3 e5 2. g4 Qh4# 0-1"
        review["moves"] = []
        self.data["gameReviews"] = [review]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.wait_for_selector("#game-replay-explore-status")
        self.page.wait_for_function("document.querySelector('#game-replay-explore-status').textContent.includes('White to move')")
        self.page.evaluate("""() => {
            const originalFetch = window.fetch;
            window.engineAttempts = 0;
            window.holdPosition = true;
            window.fetch = (url, options) => {
              if (url === '/api/explore-position' && window.holdPosition) {
                window.holdPosition = false;
                return new Promise(resolve => { window.resumePosition = () => resolve(originalFetch(url, options)); });
              }
              if (url === '/api/stream-position') {
                window.engineAttempts++;
                if (window.engineAttempts === 1) return Promise.reject(new Error('Engine unavailable'));
                return Promise.resolve(new Response(
                  JSON.stringify({index: 1, depth: 12, cp: 30, mate: null, line: '1... e5'}) + '\\n' +
                  JSON.stringify({complete: true}) + '\\n'));
              }
              return originalFetch(url, options);
            };
        }""")
        self.page.locator("#game-replay-next").click()
        self.page.wait_for_function("typeof window.resumePosition === 'function'")
        toggle = self.page.get_by_role("switch", name="Engine")
        toggle.check()
        self.assertIn("Loading position", self.page.locator("#game-replay-live").inner_text())
        toggle.uncheck()
        self.page.evaluate("window.resumePosition()")
        self.page.wait_for_function("document.querySelector('#game-replay-explore-status').textContent.includes('Black to move')")
        self.assertEqual(self.page.evaluate("window.engineAttempts"), 0)
        toggle.check()
        self.page.wait_for_function("document.querySelector('#game-replay-live').textContent.includes('Engine unavailable')")
        self.assertIn("off and on to retry", self.page.locator("#game-replay-live").inner_text())
        toggle.uncheck()
        toggle.check()
        self.page.wait_for_function("document.querySelector('#game-replay-live').textContent.includes('1... e5')")
        self.assertEqual(self.page.evaluate("window.engineAttempts"), 2)
        self.page.locator("#game-replay-last").click()
        self.page.wait_for_function("document.querySelector('#game-replay-live').textContent.includes('game has ended')")
        self.assertEqual(self.page.evaluate("window.engineAttempts"), 2)

    def test_custom_puzzle_from_game_can_be_practised_and_backed_up(self):
        self.data["gameReviews"] = [game_review("review", "Alice")]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.locator('[data-game-index="1"]').click()
        self.page.wait_for_function("document.querySelector('#game-replay-explore-status').textContent.includes('Black to move')")
        self.page.locator("#snapshot-replay").click()
        self.page.locator("#custom-puzzle-name").fill("Sicilian idea")
        self.page.locator("#custom-puzzle-category").fill("Deflection")
        self.assertEqual(self.page.locator('#custom-puzzle-categories option[value="Skewer"]').count(), 1)
        self.page.locator("#custom-puzzle-lines").fill("1... Qh4")
        self.page.locator('#custom-puzzle-form button[type="submit"]').click()
        self.page.get_by_text("Line 1: invalid or illegal move 'Qh4'.", exact=True).wait_for()
        self.assertNotIn("customPuzzles", self.saved_data())
        self.page.locator("#custom-puzzle-lines").fill("1... c5! 2. Nf3\n1... e5 2. Nf3")
        self.page.route("**/api/data", lambda route: route.fulfill(status=500, json={"error": "Storage unavailable"}), times=1)
        self.page.locator('#custom-puzzle-form button[type="submit"]').click()
        self.page.get_by_text("Storage unavailable", exact=True).wait_for()
        self.assertIn("c5", self.page.locator("#custom-puzzle-lines").input_value())
        self.assertTrue(self.page.get_by_role("button", name="Remove Deflection").is_visible())
        self.assertNotIn("customPuzzles", self.saved_data())
        self.page.locator('#custom-puzzle-form button[type="submit"]').click()
        self.page.get_by_text("Custom puzzle saved.", exact=True).wait_for()
        saved = self.saved_data()
        item = saved["customPuzzles"][0]
        self.assertEqual(item["categories"], ["Deflection"])
        self.assertEqual(item["fen"], game_replay("1. e4 e5 1-0")["moves"][0]["fen"])
        self.assertEqual(saved["sets"], self.data["sets"])
        self.assertEqual(len(item["lines"]), 2)
        invalid = copy.deepcopy(saved)
        invalid["customPuzzles"].append(copy.deepcopy(item))
        self.assertIn("invalid custom puzzles", self.page.evaluate(
            "(data) => { try { validateData(data); return 'valid'; } catch (e) { return e.message; } }", invalid))

        self.page.locator("#tracker-workspace-button").click()
        self.page.locator("#tactics-custom").click()
        self.assertTrue(self.page.locator("#custom-puzzles").is_visible())
        self.assertTrue(self.page.locator("#woodpecker-content").is_hidden())
        self.page.reload()
        self.page.locator("#tactics-custom").click()
        self.assertNotIn("Deflection", self.page.locator("#custom-puzzle-list").inner_text())
        self.page.set_viewport_size({"width": 1365, "height": 768})
        self.page.locator("[data-custom-open]").click()
        self.page.locator("#custom-practice-board button").first.wait_for()
        self.assertNotIn("Deflection", self.page.locator("#custom-practice").inner_text())
        self.assertTrue(self.page.locator("#custom-practice-history").is_hidden())
        dialog = self.page.locator("#custom-practice")
        self.assertTrue(dialog.evaluate("(el) => el.matches(':modal')"))
        box = dialog.bounding_box()
        self.assertEqual(box["width"], 920)
        self.assertGreater(box["x"], 0)
        self.assertGreater(box["y"], 0)
        self.page.keyboard.press("Escape")
        self.assertFalse(dialog.evaluate("(el) => el.open"))
        self.assertTrue(self.page.locator("[data-custom-open]").evaluate("(el) => document.activeElement === el"))
        self.page.locator("[data-custom-open]").click()
        self.page.locator("#custom-practice-board button").first.wait_for()
        board = self.page.locator("#custom-practice-board").bounding_box()
        controls = self.page.locator('[data-custom-action="check"]').bounding_box()
        self.assertGreaterEqual(controls["x"], board["x"] + board["width"])
        self.assertLessEqual(dialog.evaluate("(el) => el.scrollHeight - el.clientHeight"), 1)
        self.page.set_viewport_size({"width": 320, "height": 844})
        self.assertLessEqual(dialog.evaluate("(el) => el.scrollWidth - el.clientWidth"), 1)
        self.assertLessEqual(self.page.locator("#custom-practice-board").bounding_box()["width"], 280)
        self.page.set_viewport_size({"width": 1365, "height": 768})
        self.assertEqual(self.page.locator("#custom-practice [role=timer]").count(), 0)
        self.page.locator('#custom-practice-board [data-square="c7"]').click()
        self.page.locator('#custom-practice-board [data-square="c5"]').click()
        self.page.wait_for_function("document.querySelector('#custom-practice-history').textContent.includes('Nf3')")
        self.page.wait_for_function("document.querySelector('#custom-practice-status').textContent === ''")
        first_square = self.page.locator("#custom-practice-board [data-square]").first.get_attribute("data-square")
        self.page.locator('[data-custom-action="flip"]').click()
        self.assertNotEqual(self.page.locator("#custom-practice-board [data-square]").first.get_attribute("data-square"), first_square)
        self.page.locator('[data-custom-action="flip"]').click()
        self.page.locator('[data-custom-action="check"]').click()
        self.assertIn("Correct", self.page.locator("#custom-practice-status").inner_text())
        self.page.locator('[data-custom-action="back"]').click()
        self.page.wait_for_function("!document.querySelector('#custom-practice-history').textContent.includes('Nf3')")
        self.page.locator('#custom-practice-board [data-square="g1"]').click()
        self.page.locator('#custom-practice-board [data-square="f3"]').click()
        self.page.wait_for_function("document.querySelector('#custom-practice-history').textContent.includes('Nf3')")
        self.page.locator('[data-custom-action="check"]').click()
        self.assertEqual(self.page.locator("#custom-practice-status").inner_text(), "Correct ✓")
        self.assertEqual(self.page.locator("#custom-practice-status").evaluate("(el) => getComputedStyle(el).color"), "rgb(37, 107, 81)")
        self.page.locator('[data-custom-action="reset"]').click()
        self.page.wait_for_function("document.querySelector('#custom-practice-history').textContent === ''")
        self.assertTrue(self.page.locator("#custom-practice-history").is_hidden())
        self.page.locator('#custom-practice-board [data-square="a7"]').click()
        self.page.locator('#custom-practice-board [data-square="a6"]').click()
        self.page.wait_for_function("document.querySelector('#custom-practice-history').textContent.includes('a6')")
        self.page.locator('[data-custom-action="check"]').click()
        self.assertEqual(self.page.locator("#custom-practice-status").inner_text(), "Wrong ✗")
        self.assertNotEqual(self.page.locator("#custom-practice-status").evaluate("(el) => getComputedStyle(el).color"), "rgb(37, 107, 81)")
        self.page.get_by_role("button", name="Check solution").click()
        self.assertIn("c5", self.page.locator("#custom-practice-solution").inner_text())
        self.page.evaluate("""() => {
            window.originalFetch = window.fetch;
            window.fetch = (url, options) => {
                if (url !== '/api/explore-position') return window.originalFetch(url, options);
                window.pendingPracticeSignal = options.signal;
                return new Promise((resolve, reject) => options.signal.addEventListener(
                    'abort', () => reject(new DOMException('Aborted', 'AbortError')), {once: true}));
            };
        }""")
        self.page.locator('[data-custom-action="reset"]').click()
        self.assertTrue(self.page.evaluate("!!window.pendingPracticeSignal"))
        self.page.locator("#custom-practice-close").click()
        self.assertFalse(dialog.evaluate("(el) => el.open"))
        self.assertTrue(self.page.evaluate("window.pendingPracticeSignal.aborted"))
        self.page.evaluate("window.fetch = window.originalFetch")
        self.page.locator("[data-custom-edit]").click()
        self.assertTrue(self.page.get_by_role("button", name="Remove Deflection").is_visible())
        self.page.locator("#custom-puzzle-category").fill("Skewer")
        self.page.locator("#custom-puzzle-category").press("Enter")
        self.assertTrue(self.page.get_by_role("button", name="Remove Skewer").is_visible())
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#custom-dialog-close").click()
        self.assertTrue(self.page.locator("#custom-puzzle-dialog").evaluate("(el) => el.open"))
        self.page.locator("#custom-puzzle-lines").fill("1... e5")
        self.page.locator('#custom-puzzle-form button[type="submit"]').click()
        self.page.wait_for_function("document.querySelector('#custom-puzzle-dialog').open === false")
        self.assertEqual(self.saved_data()["customPuzzles"][0]["text"], "1... e5")
        self.assertEqual(self.saved_data()["customPuzzles"][0]["categories"], ["Deflection", "Skewer"])
        self.assertNotIn("Skewer", self.page.locator("#custom-puzzle-list").inner_text())
        self.page.locator("#tactics-woodpecker").click()
        with self.page.expect_download() as backup_event:
            self.page.locator("#backup-button").click()
        with open(backup_event.value.path(), encoding="utf-8") as file:
            backup_item = json.load(file)["customPuzzles"][0]
            self.assertEqual((backup_item["text"], backup_item["categories"]), ("1... e5", ["Deflection", "Skewer"]))
        self.page.locator("#tactics-custom").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("[data-custom-delete]").click()
        self.page.get_by_text("Custom puzzle deleted.", exact=True).wait_for()
        self.page.locator("#tactics-woodpecker").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#backup-file").set_input_files(backup_event.value.path())
        self.page.get_by_text("Backup restored.", exact=True).wait_for()
        self.assertEqual(self.saved_data()["customPuzzles"][0]["text"], "1... e5")
        self.assertEqual(self.saved_data()["customPuzzles"][0]["categories"], ["Deflection", "Skewer"])

    def capture_position_pgn(self, board):
        self.page.evaluate("""() => {
            window.copiedPgn = null;
            Object.defineProperty(navigator, 'clipboard', {configurable: true,
                value: {writeText: async (text) => { window.copiedPgn = text; }}});
        }""")
        self.page.locator(f'[data-copy-pgn="{board}"]').click()
        self.page.wait_for_function("typeof window.copiedPgn === 'string'")
        game = chess.pgn.read_game(io.StringIO(self.page.evaluate("window.copiedPgn")))
        self.assertFalse(game.errors)
        return game

    def test_copy_pgn_for_puzzles_and_openings_uses_only_displayed_moves(self):
        black_start = "7k/8/8/8/8/8/P7/7K b - - 0 42"
        self.data["sets"][0]["puzzles"] = {"1": chess.STARTING_FEN}
        self.data["customPuzzles"] = [{
            "id": "black", "name": "Black puzzle", "fen": black_start, "source": "",
            "text": "42... Kg8 43. a4", "lines": [[
                {"uci": "h8g8", "san": "Kg8", "marked": False},
                {"uci": "a2a4", "san": "a4", "marked": False}]],
        }]
        self.data["openings"] = [{"id": "colle", "name": "Colle", "color": "white", "lines": [{
            "id": "main", "name": "Main", "text": "d4 d5 Nf3", "notes": "",
            "moves": [{"uci": uci, "san": san, "marked": False}
                      for uci, san in (("d2d4", "d4"), ("d7d5", "d5"), ("g1f3", "Nf3"))],
        }]}]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator(".open-puzzle").first.click()
        self.page.locator("#puzzle-board button").first.wait_for()
        self.assertEqual(list(self.capture_position_pgn("puzzle").mainline_moves()), [])
        for square in ("e2", "e4"):
            self.page.locator(f'#puzzle-board [data-square="{square}"]').click()
        self.page.wait_for_function("document.querySelector('#puzzle-history').textContent.includes('e4')")
        self.assertEqual([move.uci() for move in self.capture_position_pgn("puzzle").mainline_moves()], ["e2e4"])
        self.page.locator("#puzzle-close").click()
        self.page.locator("#tactics-custom").click()
        self.page.locator("[data-custom-open]").click()
        self.page.locator("#custom-practice-board button").first.wait_for()
        game = self.capture_position_pgn("custom")
        self.assertEqual(game.board().fen(), black_start)
        self.assertEqual(list(game.mainline_moves()), [])
        for square in ("h8", "g8"):
            self.page.locator(f'#custom-practice-board [data-square="{square}"]').click()
        self.page.wait_for_function("document.querySelector('#custom-practice-history').textContent.includes('a4')")
        game = self.capture_position_pgn("custom")
        self.assertEqual([move.uci() for move in game.mainline_moves()], ["h8g8", "a2a4"])
        self.assertEqual(game.board().fullmove_number, 42)
        self.page.locator("#custom-practice-close").click()
        self.page.locator("#openings-workspace-button").click()
        self.opening_action("study")
        self.page.locator("#opening-board-next").click()
        self.page.wait_for_function("document.querySelector('#opening-board-history').textContent === '1. d4'")
        game = self.capture_position_pgn("opening")
        self.assertEqual([move.uci() for move in game.mainline_moves()], ["d2d4"])
        self.page.locator("#opening-board-back").click()
        self.page.wait_for_function("document.querySelector('#opening-board-history').textContent === 'Starting position'")
        self.assertEqual(list(self.capture_position_pgn("opening").mainline_moves()), [])

    def test_copy_pgn_for_analysis_includes_game_prefix_and_handles_clipboard_failure(self):
        review = game_review("copy", "Alice")
        review["pgn"] = '[White "Alice"]\n[Black "B"]\n\n1. e4 e5 2. Nf3 Nc6 1-0'
        self.data["gameReviews"] = [review]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("copy")
        self.page.locator("#game-replay-board button").first.wait_for()
        self.page.locator("#game-replay-next").click()
        self.page.wait_for_function("document.querySelector('#game-replay-current').textContent.includes('e4')")
        game = self.capture_position_pgn("replay")
        self.assertEqual([move.uci() for move in game.mainline_moves()], ["e2e4"])
        self.assertEqual(game.headers["Result"], "*")
        for square in ("c7", "c5"):
            self.page.locator(f'#game-replay-board [data-square="{square}"]').click()
        self.page.wait_for_function("document.querySelector('#game-replay-variation').textContent.includes('c5')")
        game = self.capture_position_pgn("replay")
        self.assertEqual([move.uci() for move in game.mainline_moves()], ["e2e4", "c7c5"])
        self.assertEqual(game.headers["White"], "Alice")
        self.open_study()
        self.page.locator("#position-explorer .explorer-position button").first.wait_for()
        for square in ("d2", "d4"):
            self.page.locator(f'#position-explorer [data-square="{square}"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent.includes('d4')")
        self.assertEqual([move.uci() for move in self.capture_position_pgn("study").mainline_moves()], ["d2d4"])
        self.page.evaluate("""() => {
            navigator.clipboard.writeText = async () => { throw new Error('Permission denied'); };
        }""")
        self.page.locator('[data-copy-pgn="study"]').click()
        self.page.get_by_text("Could not copy PGN: Permission denied", exact=True).wait_for()
        self.assertEqual(self.page.locator('[data-copy-pgn="study"]').inner_text(), "Copy PGN")
        self.assertFalse(self.page.locator('[data-copy-pgn="study"]').is_disabled())
        self.assertEqual(list(self.capture_position_pgn("study").mainline_moves())[0].uci(), "d2d4")

    def test_home_review_queues_only_include_eligible_items(self):
        self.data["customPuzzles"] = [{
            "id": identifier, "name": identifier, "fen": chess.STARTING_FEN, "source": "",
            "text": "1. e4", "lines": [[{"uci": "e2e4", "san": "e4", "marked": False}]],
            "needsPractice": identifier != "clean",
        } for identifier in ("failed", "clean", "another")]
        self.data["openings"] = [{
            "id": identifier, "name": identifier, "color": "white", "lines": [{
                "id": identifier, "name": identifier, "text": "d4", "notes": "",
                "moves": [{"uci": "d2d4", "san": "d4", "marked": False}],
                **({"review": {"interval": 0, "due": "2099-01-01", "needsPractice": True}}
                   if identifier == "future" else {}),
            }],
        } for identifier in ("due", "future", "new")]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#home-workspace-button").click()
        self.assertEqual(self.page.locator(".workspace-link:not(.settings-link)").all_inner_texts(),
                         ["Home", "Tactics", "Openings", "Analysis", "Journal"])
        self.assertEqual(self.page.locator(".home-card h3").all_inner_texts(),
                         ["Tactics", "Openings", "Game Analysis", "Chess Journal"])
        self.assertIn("2 need practice", self.page.locator("#home-custom-status").inner_text())
        self.page.locator('#home-workspace [data-start-review="custom"]').click()
        self.assertEqual(self.page.locator("#custom-practice-title").inner_text(), "failed")
        self.page.locator("#custom-practice-next").click()
        self.assertEqual(self.page.locator("#custom-practice-title").inner_text(), "another")
        self.assertTrue(self.page.locator("#custom-practice-next").is_disabled())
        self.page.locator("#custom-practice-close").click()
        self.page.locator("#home-workspace-button").click()
        self.assertIn("2 lines ready", self.page.locator("#home-openings-status").inner_text())
        self.page.locator('#home-workspace [data-start-review="openings"]').click()
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
        self.assertIn("due", self.page.locator("#opening-board-title").inner_text())
        for square in ("d2", "d4"):
            self.page.locator(f'#opening-board [data-square="{square}"]').click()
        self.page.locator("#opening-board-status").get_by_text("End of line. Next review: ", exact=False).wait_for()
        self.page.locator("#opening-review-next").click()
        self.page.locator("#opening-board-status").get_by_text("Your move.", exact=True).wait_for()
        self.assertIn("new", self.page.locator("#opening-board-title").inner_text())
        self.assertTrue(self.page.locator("#opening-review-next").is_disabled())

    def test_custom_puzzle_autoplays_first_matching_opponent_reply(self):
        self.data["customPuzzles"] = [{
            "id": "reply", "name": "Reply", "fen": chess.STARTING_FEN, "source": "",
            "text": "1. e4 e5\n1. e4 c5", "lines": [
                [{"uci": "e2e4", "san": "e4", "marked": False},
                 {"uci": "e7e5", "san": "e5", "marked": False}],
                [{"uci": "e2e4", "san": "e4", "marked": False},
                 {"uci": "c7c5", "san": "c5", "marked": False}],
            ],
        }]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#tracker-workspace-button").click()
        self.page.locator("#tactics-custom").click()
        self.page.locator("[data-custom-open]").click()
        self.page.locator("#custom-practice-board button").first.wait_for()
        for square in ("e2", "e4"):
            self.page.locator(f'#custom-practice-board [data-square="{square}"]').click()
        self.page.get_by_text("Opponent is thinking…", exact=True).wait_for()
        self.assertNotIn("e5", self.page.locator("#custom-practice-history").inner_text())
        self.page.wait_for_function("document.querySelector('#custom-practice-history').textContent.includes('e5')")
        self.page.locator('[data-custom-action="check"]').click()
        self.assertIn("Correct", self.page.locator("#custom-practice-status").inner_text())

    def test_custom_practice_next_and_priority(self):
        self.data["customPuzzles"] = [{
            "id": identifier, "name": name, "fen": chess.STARTING_FEN, "source": "Saved position",
            "text": "1. e4", "lines": [[{"uci": "e2e4", "san": "e4", "marked": False}]],
        } for identifier, name in (("first", "First"), ("second", "Second"), ("third", "Third"))]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#tactics-custom").click()
        self.page.locator('[data-custom-open="first"]').click()
        self.page.locator("#custom-practice-board button").first.wait_for()
        self.page.locator('[data-custom-action="check"]').click()
        self.assertIn("Play a line", self.page.locator("#custom-practice-status").inner_text())
        self.page.locator('#custom-practice-board [data-square="d2"]').click()
        self.page.locator('#custom-practice-board [data-square="d4"]').click()
        self.page.wait_for_function("document.querySelector('#custom-practice-history').textContent.includes('d4')")
        self.page.locator('[data-custom-action="check"]').click()
        self.page.wait_for_function("!document.querySelector('#custom-practice').inert")
        self.assertTrue(self.saved_data()["customPuzzles"][0]["needsPractice"])
        self.assertIn("Needs practice", self.page.locator(".custom-puzzle-row").first.inner_text())
        self.page.locator('[data-custom-action="reset"]').click()
        self.page.wait_for_function("document.querySelector('#custom-practice-history').textContent === ''")
        self.page.locator('#custom-practice-board [data-square="e2"]').click()
        self.page.locator('#custom-practice-board [data-square="e4"]').click()
        self.page.wait_for_function("document.querySelector('#custom-practice-history').textContent.includes('e4')")
        self.page.locator('[data-custom-action="check"]').click()
        self.assertEqual(self.page.locator("#custom-practice-status").inner_text(), "Correct ✓")
        self.assertTrue(self.saved_data()["customPuzzles"][0]["needsPractice"])
        self.page.locator("#custom-practice-next").click()
        self.assertEqual(self.page.locator("#custom-practice-title").inner_text(), "Second")
        self.page.locator("#custom-practice-board button").first.wait_for()
        self.page.locator('[data-custom-action="reveal"]').click()
        self.page.wait_for_function("!document.querySelector('#custom-practice').inert")
        self.assertTrue(self.saved_data()["customPuzzles"][1]["needsPractice"])
        self.page.locator("#custom-practice-next").click()
        self.assertEqual(self.page.locator("#custom-practice-title").inner_text(), "Third")
        self.assertTrue(self.page.locator("#custom-practice-next").is_disabled())
        self.page.locator("#custom-practice-close").click()
        self.page.reload()
        self.page.locator("#tactics-custom").click()
        self.assertEqual(self.page.locator(".custom-puzzle-row strong").all_inner_texts(), ["First", "Second", "Third"])
        self.page.locator('[data-custom-open="first"]').click()
        self.page.locator("#custom-practice-board button").first.wait_for()
        self.page.locator('#custom-practice-board [data-square="e2"]').click()
        self.page.locator('#custom-practice-board [data-square="e4"]').click()
        self.page.wait_for_function("document.querySelector('#custom-practice-history').textContent.includes('e4')")
        self.page.locator('[data-custom-action="check"]').click()
        self.page.wait_for_function("!document.querySelector('#custom-practice').inert")
        self.assertFalse(self.saved_data()["customPuzzles"][0]["needsPractice"])
        self.page.locator('[data-custom-action="reveal"]').click()
        self.assertFalse(self.saved_data()["customPuzzles"][0]["needsPractice"])
        self.page.locator("#custom-practice-close").click()
        self.assertEqual(self.page.locator(".custom-puzzle-row strong").all_inner_texts(), ["Second", "First", "Third"])
        self.page.locator('[data-custom-edit="second"]').click()
        self.page.locator('#custom-puzzle-form button[type="submit"]').click()
        self.page.wait_for_function("!document.querySelector('#custom-puzzle-dialog').open")
        self.assertTrue(self.saved_data()["customPuzzles"][1]["needsPractice"])

    def test_custom_puzzle_can_report_priority_save_failure(self):
        self.data["customPuzzles"] = [{
            "id": "one", "name": "One", "fen": chess.STARTING_FEN, "source": "Saved position",
            "text": "1. e4", "lines": [[{"uci": "e2e4", "san": "e4", "marked": False}]],
        }]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#tactics-custom").click()
        self.page.locator('[data-custom-open="one"]').click()
        self.page.locator("#custom-practice-board button").first.wait_for()
        self.page.route("**/api/data", lambda route: route.fulfill(status=500, json={"error": "Storage unavailable"}), times=1)
        self.page.locator('[data-custom-action="reveal"]').click()
        self.page.get_by_text("Could not save practice status: Storage unavailable", exact=False).wait_for()
        self.assertNotIn("needsPractice", self.saved_data()["customPuzzles"][0])
        self.page.locator('[data-custom-action="reveal"]').click()
        self.page.wait_for_function("!document.querySelector('#custom-practice').inert")
        self.assertTrue(self.saved_data()["customPuzzles"][0]["needsPractice"])

    def test_existing_custom_puzzle_can_be_categorized(self):
        self.data["customPuzzles"] = [{
            "id": "legacy", "name": "Old puzzle", "fen": chess.STARTING_FEN, "source": "Saved position",
            "category": "Fork", "text": "1. e4", "lines": [[{"uci": "e2e4", "san": "e4", "marked": False}]],
        }]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#tactics-custom").click()
        self.assertNotIn("Fork", self.page.locator("#custom-puzzle-list").inner_text())
        self.page.locator("[data-custom-edit]").click()
        self.assertEqual(self.page.locator("#custom-puzzle-category").input_value(), "")
        self.assertTrue(self.page.get_by_role("button", name="Remove Fork").is_visible())
        self.page.locator("#custom-puzzle-category").fill("fOrK")
        self.page.locator("#custom-category-add").click()
        self.assertIn("already added", self.page.locator("#custom-dialog-status").inner_text())
        self.page.set_viewport_size({"width": 320, "height": 844})
        long_category = "A" * 100
        self.page.locator("#custom-puzzle-category").fill(long_category)
        self.page.locator("#custom-category-add").click()
        self.assertLessEqual(self.page.locator("#custom-puzzle-dialog").evaluate("(el) => el.scrollWidth - el.clientWidth"), 1)
        self.page.get_by_role("button", name=f"Remove {long_category}").click()
        self.page.locator("#custom-puzzle-category").fill("  Back rank net  ")
        self.page.locator('#custom-puzzle-form button[type="submit"]').click()
        self.page.wait_for_function("document.querySelector('#custom-puzzle-dialog').open === false")
        self.assertEqual(self.saved_data()["customPuzzles"][0]["categories"], ["Fork", "Back rank net"])
        self.assertNotIn("category", self.saved_data()["customPuzzles"][0])
        self.page.locator("[data-custom-edit]").click()
        self.assertEqual(self.page.locator('#custom-puzzle-categories option[value="Back rank net"]').count(), 1)
        self.page.get_by_role("button", name="Remove Fork").click()
        self.page.locator('#custom-puzzle-form button[type="submit"]').click()
        self.page.wait_for_function("document.querySelector('#custom-puzzle-dialog').open === false")
        self.assertEqual(self.saved_data()["customPuzzles"][0]["categories"], ["Back rank net"])
        invalid = self.saved_data()
        invalid["customPuzzles"][0]["categories"] = ["Fork", " fork "]
        self.assertIn("invalid custom puzzles", self.page.evaluate(
            "(data) => { try { validateData(data); return 'valid'; } catch (e) { return e.message; } }", invalid))

    def test_snapshot_variation_and_study_position_without_losing_drafts(self):
        self.data["gameReviews"] = [game_review("review", "Alice")]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.locator('[data-game-index="1"]').click()
        self.page.wait_for_function("document.querySelector('#game-replay-explore-status').textContent.includes('Black to move')")
        self.page.locator('#game-replay-board [data-square="c7"]').click()
        self.page.locator('#game-replay-board [data-square="c5"]').click()
        self.page.get_by_text("Trying: 1... c5", exact=True).wait_for()
        self.page.locator("#snapshot-replay").click()
        self.assertEqual(self.page.locator("#custom-puzzle-lines").input_value(), "1... c5")
        self.page.locator("#custom-puzzle-lines").fill("1... c5 2. Nf3")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#custom-dialog-close").click()
        self.assertTrue(self.page.locator("#custom-puzzle-dialog").evaluate("(el) => el.open"))
        self.page.locator('#custom-puzzle-form button[type="submit"]').click()
        self.page.get_by_text("Custom puzzle saved.", exact=True).wait_for()
        self.assertEqual(self.saved_data()["customPuzzles"][0]["fen"],
                         game_replay("1. e4 c5 1-0")["moves"][0]["fen"])
        self.assertNotIn("c5", self.saved_data()["customPuzzles"][0]["source"])
        self.open_study()
        self.page.locator('[data-field="whyPlayed"]').fill("Keep this draft")
        self.page.locator("#snapshot-study").click()
        self.page.locator("#custom-puzzle-lines").fill("1. d4 d5")
        self.page.locator('#custom-puzzle-form button[type="submit"]').click()
        self.page.wait_for_function("document.querySelector('#custom-puzzle-dialog').open === false")
        self.assertEqual(self.saved_data()["customPuzzles"][1]["fen"], chess.STARTING_FEN)
        self.assertEqual(self.page.locator('[data-field="whyPlayed"]').input_value(), "Keep this draft")

    def test_tactics_navigation_protects_woodpecker_changes(self):
        self.page.locator('[aria-label="Exercise 1 result"]').select_option("1")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#tactics-custom").click()
        self.assertTrue(self.page.locator("#woodpecker-content").is_visible())
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#tactics-custom").click()
        self.assertTrue(self.page.locator("#custom-puzzles").is_visible())
        self.page.locator("#tactics-woodpecker").click()
        self.page.locator(".timer-button").first.click()
        self.page.locator("#tactics-custom").click()
        self.assertTrue(self.page.locator("#woodpecker-content").is_visible())
        self.assertIn("Stop the exercise timer", self.page.locator("#notice").inner_text())
        self.page.locator(".timer-button").first.click()

    def test_terminal_game_position_cannot_be_snapshotted(self):
        review = game_review("review", "Alice")
        review.update(pgn="1. f3 e5 2. g4 Qh4# 0-1", result="0-1", moves=[])
        self.data["gameReviews"] = [review]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.locator("#game-replay-last").click()
        self.page.wait_for_function("document.querySelector('#game-replay-explore-status').textContent.includes('Game over')")
        self.assertTrue(self.page.locator("#snapshot-replay").is_disabled())

    def test_game_replay_controls_are_compact_and_responsive(self):
        review = game_review("review", "Alice")
        review.update(assessments=game_assessments(review["pgn"]), assessmentEngine="Stockfish 19", assessmentDepth=16)
        self.data["gameReviews"] = [review]
        self.data["journalNotes"] = [{"id": "idea", "title": "Idea", "source": "", "chapter": "", "notes": "Notes", "cue": ""}]
        write_json(Handler.data_path, self.data)
        self.page.set_viewport_size({"width": 1366, "height": 900})
        self.page.reload()
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.wait_for_selector("#game-replay-moves")
        heading = self.page.locator("#game-replay .review-heading")
        title = heading.locator("h3").bounding_box()
        for selector in ("#review-opening > summary", "#game-replay-journal > summary"):
            control = self.page.locator(selector).bounding_box()
            self.assertGreater(control["x"], title["x"] + title["width"])
            self.assertLessEqual(abs(control["y"] - title["y"]), 25)
        engine = heading.get_by_role("switch", name="Engine").bounding_box()
        self.assertGreater(engine["x"], title["x"] + title["width"])
        self.assertLessEqual(abs(engine["y"] - title["y"]), 25)
        panel = self.page.locator(".game-replay-panel")
        self.assertIn("Stockfish 19, depth 16.", panel.inner_text())
        self.assertNotIn("Ratings are MollyChess", panel.inner_text())
        self.assertNotIn("Analysis options", panel.inner_text())
        self.assertEqual(self.page.locator("[data-assess-game]").inner_text(), "Reanalyse all moves")
        self.page.get_by_label("About game analysis").click()
        self.assertIn("keeps your existing study positions, notes and links", self.page.locator(".game-replay-panel .analysis-info p").inner_text())
        self.page.get_by_label("About game analysis").click()
        for width in (390, 320):
            self.page.set_viewport_size({"width": width, "height": 844})
            for selector, panel_selector in (("#review-opening > summary", ".review-opening-panel"),
                                             ("#game-replay-journal > summary", ".replay-journal-panel")):
                self.page.locator(selector).click()
                bounds = self.page.locator(panel_selector).bounding_box()
                self.assertGreaterEqual(bounds["x"], 0)
                self.assertLessEqual(bounds["x"] + bounds["width"], width)
                self.page.locator(selector).click()
            self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"),
                                 self.page.evaluate("document.documentElement.clientWidth"))

    def test_old_review_assessment_and_interactive_variation_preserve_notes(self):
        review = game_review("review", "Alice")
        review["openingLink"] = {"openingId": "opening", "lineId": ""}
        self.data["openings"] = [{"id": "opening", "name": "Opening", "color": "white", "lines": []}]
        self.data["gameReviews"] = [review]
        assessments = game_assessments(review["pgn"])
        self.page.route("**/api/analyse-game", lambda route: route.fulfill(json={
            **review, "moves": [], "assessments": assessments, "depth": 16, "engine": "Test",
        }))
        self.page.route("**/api/analyse-game", lambda route: route.fulfill(
            status=500, json={"error": "Engine unavailable"}), times=1)
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.locator("[data-assess-game]").click()
        self.page.get_by_text("Engine unavailable", exact=True).wait_for()
        self.assertEqual(self.saved_data()["gameReviews"][0], review)
        self.page.locator("[data-assess-game]").click()
        self.page.wait_for_selector(".move-rating", state="attached")
        self.assertEqual(self.page.locator(".move-rating").all_text_contents(), ["Best", "Best"])
        saved = self.saved_data()["gameReviews"][0]
        self.assertEqual(saved["moves"], review["moves"])
        self.assertEqual(saved["openingLink"], review["openingLink"])
        self.assertEqual(saved["assessments"], assessments)
        self.assertEqual(self.page.locator("[data-assess-game]").inner_text(), "Reanalyse all moves")
        self.page.locator("[data-assess-game]").click()
        self.page.wait_for_function("document.querySelector('#analysis-status').textContent === 'Analysis complete and saved.'")
        self.assertEqual(self.saved_data()["gameReviews"][0]["moves"], review["moves"])
        self.assertEqual(self.saved_data()["gameReviews"][0]["openingLink"], review["openingLink"])
        self.page.locator('[data-game-index="1"]').click()
        self.page.wait_for_function("document.querySelector('#game-replay-explore-status').textContent.includes('Black to move')")
        self.page.locator('#game-replay-board [data-square="c7"]').click()
        self.page.locator('#game-replay-board [data-square="c5"]').click()
        self.page.get_by_text("Trying: 1... c5", exact=True).wait_for()
        self.assertIn("black pawn", self.page.locator('#game-replay-board [data-square="c5"]').get_attribute("aria-label"))
        records = [{"index": 1, "depth": 16, "cp": 15, "mate": None, "line": "2. Nf3"},
                   {"complete": True, "depth": 16}]
        self.page.route("**/api/stream-position", lambda route: route.fulfill(
            content_type="application/x-ndjson", body="".join(json.dumps(record) + "\n" for record in records)))
        self.page.get_by_role("switch", name="Engine").check()
        self.page.wait_for_function("document.querySelector('#game-replay-live').textContent.includes('2. Nf3')")
        self.page.locator('[data-replay-variation="reset"]').click()
        self.page.wait_for_function("document.querySelector('#game-replay-explore-status').textContent.includes('Black to move')")
        self.assertIn("black pawn", self.page.locator('#game-replay-board [data-square="c7"]').get_attribute("aria-label"))
        self.assertEqual(self.saved_data()["gameReviews"][0]["pgn"], review["pgn"])
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.wait_for_selector(".move-rating", state="attached")
        self.assertEqual(self.page.locator(".move-rating").count(), 2)

    def test_opening_match_prompts_link_and_shows_longest_lines(self):
        review = game_review("review", "Alice")
        review["pgn"] = "1. e4 e5 2. Nf3 Nc6 1-0"
        def line(identifier, sans, source=None):
            board = chess.Board()
            moves = []
            for san in sans:
                move = board.parse_san(san)
                moves.append({"uci": move.uci(), "san": san, "marked": False})
                board.push(move)
            return {"id": identifier, "name": identifier, "text": " ".join(sans),
                    "notes": "", "moves": moves, **({"source": source} if source else {})}
        self.data["openings"] = [{"id": "opening", "name": "Opening", "color": "white", "lines": [
            line("Ends early", ["e4", "e5", "Nf3"]),
            line("Different move", ["e4", "e5", "Nf3", "d6"]),
            line("Earlier game", ["e4", "e5", "Nf3", "Nc6"], "game"),
            line("Other", ["d4", "d5"])]}]
        short = game_review("short", "Bob")
        short["openingLink"] = {"openingId": "opening", "lineId": ""}
        unmatched = game_review("unmatched", "Carol")
        unmatched.update(pgn="1. c4 e5 1-0", openingLink={"openingId": "opening", "lineId": ""})
        self.data["gameReviews"] = [review, short, unmatched]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.assertTrue(self.page.locator(".game-replay-opening").is_hidden())
        self.page.locator("#review-opening > summary").click()
        self.assertTrue(self.page.locator("#review-opening").evaluate("(el) => el.open"))
        self.page.locator("#review-opening-select").select_option("opening")
        self.page.locator("#review-opening-form button").click()
        self.page.get_by_text("Opening link saved.", exact=True).wait_for()
        match = self.page.locator("#game-replay-opening").inner_text()
        self.assertIn("Ends early: through 2. Nf3, line ends there", match)
        self.assertIn("Different move: through 2. Nf3, game differs at 2... Nc6", match)
        self.assertNotIn("Earlier game", match)
        self.assertNotIn("Other:", match)
        self.page.locator("#game-line-cutoff").select_option("3")
        self.assertTrue(self.page.locator("[data-save-game-line]").is_disabled())
        self.assertIn("already saved", self.page.locator("#game-replay-opening").inner_text())
        self.select_review("short")
        self.page.wait_for_selector("#game-line-cutoff")
        self.assertIn("through 1... e5, game ends there", self.page.locator("#game-replay-opening").inner_text())
        self.select_review("unmatched")
        self.page.wait_for_selector("#game-line-cutoff")
        self.assertIn("No repertoire line matches", self.page.locator("#game-replay-opening").inner_text())

    def test_game_line_matches_prefix_and_saves_explicit_cutoff(self):
        review = game_review("review", "Alice")
        review["pgn"] = "1. e4 e5 2. Nf3 Nc6 1-0"
        review["openingLink"] = {"openingId": "opening", "lineId": ""}
        review["assessments"] = game_assessments(review["pgn"])
        board = chess.Board()
        main = []
        for san in ("e4", "e5", "Bc4"):
            move = board.parse_san(san)
            main.append({"uci": move.uci(), "san": san, "marked": False})
            board.push(move)
        self.data["openings"] = [{"id": "opening", "name": "Opening", "color": "white", "lines": [
            {"id": "main", "name": "Main", "text": "e4 e5 Bc4", "notes": "", "moves": main}]}]
        self.data["gameReviews"] = [review]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.page.wait_for_selector("#game-line-cutoff")
        self.assertIn("Best match: Main: through 1... e5, game differs at 2. Nf3",
                      self.page.locator("#game-replay-opening").inner_text())
        self.assertTrue(self.page.locator("[data-save-game-line]").is_disabled())
        self.page.locator("#game-line-cutoff").select_option("2")
        self.assertIn("1... e5", self.page.locator("#game-replay-current").inner_text())
        self.assertTrue(self.page.locator("[data-save-game-line]").is_enabled())
        self.page.locator("#game-line-cutoff").select_option("3")
        self.assertIn("2. Nf3", self.page.locator("#game-replay-current").inner_text())
        self.page.route("**/api/data", lambda route: route.fulfill(status=500, json={"error": "Storage unavailable"}), times=1)
        self.page.once("dialog", lambda dialog: dialog.accept("Played line"))
        self.page.locator("[data-save-game-line]").click()
        self.page.get_by_text("Storage unavailable", exact=True).wait_for()
        self.assertEqual(len(self.saved_data()["openings"][0]["lines"]), 1)
        self.page.once("dialog", lambda dialog: dialog.accept("Played line"))
        self.page.locator("[data-save-game-line]").click()
        self.page.get_by_text("Game line saved under From games.", exact=True).wait_for()
        lines = self.saved_data()["openings"][0]["lines"]
        self.assertEqual(lines[0]["moves"], main)
        self.assertEqual(lines[1]["source"], "game")
        self.assertEqual([move["san"] for move in lines[1]["moves"]], ["e4", "e5", "Nf3"])
        self.assertIn("already saved", self.page.locator("#game-replay-opening").inner_text())
        self.assertTrue(self.page.locator("[data-save-game-line]").is_disabled())
        self.assertIn("Best match: Main", self.page.locator("#game-replay-opening").inner_text())
        self.page.locator("#openings-workspace-button").click()
        card = self.page.locator('#opening-list [data-opening-id="opening"]')
        self.assertIn("2 lines", card.inner_text())
        card.locator('[data-opening-action="open-opening"]').click()
        view = self.page.locator("#opening-view")
        self.assertIn("From games", view.inner_text())
        self.assertIn("Played line", view.inner_text())
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        card.locator('[data-opening-action="open-opening"]').click()
        self.assertIn("Played line", view.inner_text())
        self.assertEqual(self.page.evaluate("(data) => { try { validateData(data); return 'valid'; } catch (e) { return e.message; } }",
                                            self.saved_data()), "valid")
        self.page.locator("#tracker-workspace-button").click()
        with self.page.expect_download() as backup_event:
            self.page.locator("#backup-button").click()
        self.page.locator("#openings-workspace-button").click()
        card.get_by_label("Options for Opening").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        card.locator('[data-opening-action="delete-opening"]').click()
        self.page.get_by_text("Opening deleted.", exact=True).wait_for()
        self.page.locator("#tracker-workspace-button").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#backup-file").set_input_files(backup_event.value.path())
        self.page.get_by_text("Backup restored.", exact=True).wait_for()
        restored = self.saved_data()
        self.assertEqual(restored["openings"][0]["lines"][1]["source"], "game")
        self.assertEqual(restored["gameReviews"][0]["assessments"], review["assessments"])

    def test_replay_custom_black_start_and_unmatched_study_position(self):
        review = game_review("custom", "Alice")
        fen = "7k/8/8/8/8/8/P7/7K b - - 0 42"
        review.update(color="black", pgn=f'[SetUp "1"]\n[FEN "{fen}"]\n[Result "1-0"]\n\n42... Kg8 43. a4 1-0')
        review["moves"][0].update(ply=84, fen=fen, moveNumber=42, played="Kh7")
        review["openingLink"] = {"openingId": "opening", "lineId": ""}
        self.data["openings"] = [{"id": "opening", "name": "Opening", "color": "white", "lines": []}]
        self.data["gameReviews"] = [review]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("custom")
        self.page.wait_for_selector("#game-replay-moves")
        self.page.wait_for_selector("#game-replay-board button[data-square]")
        self.assertEqual(self.page.locator("#game-replay-board [data-square]").first.get_attribute("data-square"), "h1")
        self.assertEqual(self.page.locator(".game-move.key-move").count(), 0)
        self.show_engine_results()
        self.assertIn("could not be matched", self.page.locator(".game-review-highlights").inner_text())
        self.page.locator("#game-replay-next").click()
        self.assertIn("42... Kg8", self.page.locator("#game-replay-current").inner_text())
        self.assertIn("custom starting position", self.page.locator("#game-replay-opening").inner_text())
        self.assertEqual(self.page.locator("[data-save-game-line]").count(), 0)
        self.page.locator("#game-replay-next").click()
        self.assertIn("43. a4", self.page.locator("#game-replay-current").inner_text())
        self.open_study()
        self.assertIn("POSITION 1 OF 1", self.page.locator(".review-heading").inner_text())

    def test_replay_error_can_be_retried(self):
        self.data["gameReviews"] = [game_review("review", "Alice")]
        write_json(Handler.data_path, self.data)
        attempts = []
        def replay(route):
            attempts.append(True)
            if len(attempts) == 1:
                route.fulfill(status=400, json={"error": "Replay unavailable"})
            else:
                route.continue_()
        self.page.route("**/api/game-replay", replay)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.assertIn("Replay unavailable", self.page.locator("#game-replay [role=alert]").inner_text())
        self.page.locator("[data-retry-game]").click()
        self.page.wait_for_selector("#game-replay-moves")
        self.assertEqual(len(attempts), 2)

    def test_switching_reviews_ignores_a_stale_replay_response(self):
        first = game_review("first", "Alice")
        second = game_review("second", "Carol")
        second["pgn"] = "1. d4 d5 1-0"
        second["moves"] = []
        self.data["gameReviews"] = [first, second]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.evaluate("""() => {
          const original = window.fetch.bind(window);
          window.fetch = (url, options) => {
            if (url === "/api/game-replay" && JSON.parse(options.body).pgn.includes("e4")) {
              window.firstReplaySignal = options.signal;
              return new Promise(resolve => { window.finishFirstReplay = resolve; });
            }
            return original(url, options);
          };
        }""")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("first")
        self.page.wait_for_function("typeof window.finishFirstReplay === 'function'")
        self.select_review("second")
        self.page.wait_for_selector("#game-replay-moves")
        self.assertTrue(self.page.evaluate("window.firstReplaySignal.aborted"))
        self.page.evaluate("""() => window.finishFirstReplay({
          ok: true, json: async () => { window.staleReplayRead = true; return {initialFen: '', moves: []}; }
        })""")
        self.page.wait_for_function("window.staleReplayRead === true")
        self.assertIn("Carol vs B", self.page.locator("#game-replay .review-heading").inner_text())
        self.assertEqual(self.page.locator(".game-move").all_text_contents(), ["d4", "d5"])

    def test_analyze_and_save_game_review_without_affecting_training(self):
        response = {
            "pgn": '[Result "1-0"]\n\n1. e4 e5 1-0',
            "color": "white", "white": "A", "black": "B", "result": "1-0",
            "engine": "Test engine", "depth": 12,
            "moves": [{"ply": 1, "fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
                       "moveNumber": 1, "played": "e4", "best": "d4", "line": "1. d4",
                       "bestEvaluation": "+50", "playedEvaluation": "+10", "loss": 40,
                       "whyPlayed": "", "whyBetter": ""}],
        }
        response["assessments"] = game_assessments(response["pgn"])
        self.page.route("**/api/analyse-game", lambda route: route.fulfill(json=response))
        self.page.locator("#analysis-workspace-button").click()
        self.assertTrue(self.page.locator("#game-analysis").is_visible())
        self.open_games()
        self.page.locator("#analysis-import summary").click()
        self.page.locator("#analysis-pgn").fill(response["pgn"])
        self.page.locator("#analysis-form button").click()
        self.page.wait_for_function("document.querySelector('#analysis-status').textContent.includes('complete')")
        self.open_study()
        self.page.wait_for_selector(".explorer-board button")
        self.assertEqual(self.page.locator(".explorer-board button").count(), 64)
        self.assertEqual(self.saved_data()["sets"], self.data["sets"])
        self.page.locator("#home-workspace-button").click()
        self.assertTrue(self.page.locator("#home-workspace").is_visible())
        self.page.locator("#analysis-workspace-button").click()
        self.open_study()
        self.page.locator('[data-question="next"]').click()
        self.page.locator('[data-question="next"]').click()
        self.page.locator('[data-field="takeaways"]').fill("Check the opponent's threats first.")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#home-workspace-button").click()
        self.assertTrue(self.page.locator("#game-analysis").is_visible())
        self.page.locator('[data-question="previous"]').click()
        self.page.locator('[data-question="previous"]').click()
        self.page.locator('[data-field="whyPlayed"]').fill("I expected a tactic.")
        self.page.locator('[data-question="next"]').click()
        self.page.locator('[data-field="whyBetter"]').fill("It keeps the centre.")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#settings-workspace-button").click()
        self.assertTrue(self.page.locator("#game-analysis").is_visible())
        self.assertEqual(self.page.locator('[data-field="whyBetter"]').input_value(), "It keeps the centre.")
        stream_requests = []

        def stream_line(route):
            payload = route.request.post_data_json
            moves = payload["moves"]
            stream_requests.append(moves)
            move = "e7e5" if len(moves) % 2 else "d2d4"
            line = {"index": 1, "depth": 12, "move": move, "moves": [move, "d7d5"],
                    "line": "Test line", "description": "Pawn to d4", "cp": 25, "mate": None}
            self.assertEqual(payload["depth"], 16)
            played = {"type": "played", "depth": 12, "move": "e2e4", "cp": 10, "mate": None}
            after = {"type": "after", "depth": 12, "cp": 5, "mate": None}
            records = [line] + ([played, after] if not moves else []) + [{"complete": True, "depth": 12}]
            route.fulfill(status=200, content_type="application/x-ndjson",
                          body="".join(json.dumps(item) + "\n" for item in records))

        self.page.route("**/api/stream-position", stream_line)
        self.assertEqual(stream_requests, [])
        self.page.locator('[data-explorer="reveal"]').click()
        self.page.locator('.explorer-line[data-line="1"]').wait_for()
        self.assertIn("+0.25", self.page.locator(".explorer-line").first.inner_text())
        self.page.locator('[data-square="e2"]').click()
        self.page.locator('[data-square="e4"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent.includes('e4')")
        self.page.locator('.explorer-line[data-line="1"]').wait_for()
        self.assertEqual(stream_requests[-1], ["e2e4"])
        self.page.locator('[data-explorer="back"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent === 'Starting position'")
        self.page.locator('.explorer-line[data-line="1"] [data-explorer-line]').click()
        self.assertIn("Starting position", self.page.locator(".explorer-history").inner_text())
        self.page.locator('[data-explorer="next"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent.includes('d4')")
        self.page.locator('[data-explorer="next"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent.includes('d5')")
        self.page.locator('[data-explorer="reset"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent === 'Starting position'")
        self.assertEqual(self.page.locator('[data-field="whyPlayed"]').input_value(), "I expected a tactic.")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#home-workspace-button").click()
        self.assertTrue(self.page.locator("#game-analysis").is_visible())
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("#tracker-workspace-button").click()
        self.assertTrue(self.page.locator("#game-analysis").is_visible())
        self.page.locator("#save-review").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent.includes('Game review saved')")
        self.assertTrue(self.page.locator("#position-explorer").is_visible())
        self.assertEqual(self.saved_data()["gameReviews"][0]["moves"][0]["whyPlayed"], "I expected a tactic.")
        self.assertEqual(self.saved_data()["gameReviews"][0]["moves"][0]["takeaways"], "Check the opponent's threats first.")
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        review_id = self.saved_data()["gameReviews"][0]["id"]
        self.select_review(review_id)
        self.open_study()
        self.assertEqual(self.page.locator('[data-field="whyBetter"]').input_value(), "It keeps the centre.")
        self.assertEqual(self.page.locator('[data-field="takeaways"]').input_value(), "Check the opponent's threats first.")
        self.page.wait_for_selector(".explorer-board button")
        self.assertEqual(self.page.locator(".explorer-board button").count(), 64)

    def test_automatic_rapid_refresh_at_start_and_cycle_completion(self):
        requests = []

        def chess(route):
            requests.append(route.request.url)
            if route.request.url.endswith("/games/archives"):
                route.fulfill(json={"archives": []})
            elif route.request.url.endswith("/stats"):
                route.fulfill(json={"chess_rapid": {"last": {"rating": 1200}}})
            else:
                route.fulfill(json={"games": []})

        self.page.route("https://api.chess.com/pub/player/example/**", chess)
        self.page.clock.install(time="2026-12-01T12:00:00Z")
        self.data["sets"] = self.data["sets"][:1]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#tracker-workspace-button").click()
        self.page.locator('[data-tab="chess"]').click()
        self.page.locator("#chess-connect-form button").click()
        self.page.wait_for_function("document.querySelector('#auto-refresh-status').textContent.includes('complete')")
        self.assertEqual(len([url for url in requests if url.endswith("/stats")]), 1)
        self.assertTrue(self.saved_data()["profiles"]["example"]["autoRefresh"])

        self.page.clock.set_system_time("2026-12-06T12:00:00Z")
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        self.page.wait_for_function("document.querySelector('#refresh-status').textContent.includes('2026-12-06')")
        self.assertEqual(len([url for url in requests if url.endswith("/stats")]), 2)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.wait_for_timeout(100)
        self.assertEqual(len([url for url in requests if url.endswith("/stats")]), 2)

        self.page.clock.set_system_time("2026-12-08T12:00:00Z")
        self.page.locator("#tracker-workspace-button").click()
        self.page.locator('[data-tab="setup"]').click()
        self.page.locator("#cycle-finish").fill("2026-12-08")
        self.page.locator("#cycle-form button[type=submit]").click()
        self.page.wait_for_function("document.querySelector('#refresh-status').textContent.includes('2026-12-08')")
        self.assertEqual(len([url for url in requests if url.endswith("/stats")]), 3)
        self.assertEqual(self.saved_data()["sets"][0]["cycles"][0]["finish"], "2026-12-08")

    def test_automatic_rapid_follow_up_and_retry_after_reopening(self):
        requests = []
        failing = [True]

        def chess(route):
            requests.append(route.request.url)
            if failing[0]:
                route.fulfill(status=429, json={"error": "rate limited"})
            elif route.request.url.endswith("/games/archives"):
                route.fulfill(json={"archives": []})
            elif route.request.url.endswith("/stats"):
                route.fulfill(json={"chess_rapid": {"last": {"rating": 1200}}})
            else:
                route.fulfill(json={"games": []})

        self.page.route("https://api.chess.com/pub/player/example/**", chess)
        self.page.clock.install(time="2026-12-10T12:00:00Z")
        self.data["sets"] = self.data["sets"][:1]
        self.data["sets"][0]["cycles"][6].update(start="2026-12-09", finish="2026-12-10")
        self.data["profiles"]["example"]["autoRefresh"] = True
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_function("document.querySelector('#auto-refresh-status').textContent.includes('failed')")
        self.assertNotIn("refreshMilestones", self.saved_data()["profiles"]["example"])
        failing[0] = False
        self.page.reload()
        self.page.wait_for_function("document.querySelector('#auto-refresh-status').textContent.includes('complete')")
        self.assertEqual(len([url for url in requests if url.endswith("/stats")]), 1)
        self.assertEqual(len(self.saved_data()["profiles"]["example"]["refreshMilestones"]), 2)

        self.page.clock.set_system_time("2027-01-08T12:00:00Z")
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        self.page.wait_for_timeout(100)
        self.assertEqual(len([url for url in requests if url.endswith("/stats")]), 1)
        self.page.clock.set_system_time("2027-01-09T12:00:00Z")
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        self.page.wait_for_function("document.querySelector('#refresh-status').textContent.includes('2027-01-09')")
        self.assertEqual(len([url for url in requests if url.endswith("/stats")]), 2)
        self.assertEqual(len(self.saved_data()["profiles"]["example"]["refreshMilestones"]), 3)

    def test_cycle_completed_during_refresh_is_not_missed(self):
        requests = []

        def chess(route):
            requests.append(route.request.url)
            if route.request.url.endswith("/games/archives"):
                route.fulfill(json={"archives": []})
            elif route.request.url.endswith("/stats"):
                route.fulfill(json={"chess_rapid": {"last": {"rating": 1200}}})
            else:
                route.fulfill(json={"games": []})

        self.page.route("https://api.chess.com/pub/player/example/**", chess)
        self.page.clock.install(time="2026-12-06T12:00:00Z")
        self.data["sets"] = self.data["sets"][:1]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.evaluate("""() => {
            const originalFetch = window.fetch;
            window.fetch = (...args) => args[0].endsWith('/stats') && !window.refreshHeld
                ? new Promise(resolve => {
                    window.refreshHeld = true;
                    window.releaseRefresh = () => resolve(originalFetch(...args));
                  })
                : originalFetch(...args);
        }""")
        self.page.locator("#tracker-workspace-button").click()
        self.page.locator('[data-tab="chess"]').click()
        self.page.locator("#chess-connect-form button").click()
        self.page.wait_for_function("typeof window.releaseRefresh === 'function'")
        self.assertTrue(self.page.locator("#chess-connect-form button").is_disabled())
        self.page.clock.set_system_time("2026-12-08T12:00:00Z")
        self.page.locator('[data-tab="setup"]').click()
        self.page.locator("#cycle-finish").fill("2026-12-08")
        self.page.locator("#cycle-form button[type=submit]").click()
        self.page.get_by_text("Cycle saved.", exact=False).wait_for()
        self.page.evaluate("window.releaseRefresh()")
        self.page.wait_for_function("document.querySelector('#auto-refresh-status').textContent.includes('complete')")
        self.assertEqual(self.saved_data()["sets"][0]["cycles"][0]["finish"], "2026-12-08")
        self.assertEqual(len(self.saved_data()["profiles"]["example"]["refreshMilestones"]), 1)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        self.page.wait_for_function("document.querySelector('#auto-refresh-status').textContent.includes('complete')")
        self.assertEqual(len(self.saved_data()["profiles"]["example"]["refreshMilestones"]), 2)
        self.assertEqual(len([url for url in requests if url.endswith("/stats")]), 2)

    def test_recent_games_from_both_platforms_can_be_analysed_and_reopened(self):
        requests = []
        pgn = '[White "Alice"]\n[Black "Bob"]\n[Result "1-0"]\n\n1. e4 e5 1-0'
        other_pgn = '[White "Bob"]\n[Black "Alice"]\n[Result "0-1"]\n\n1. d4 d5 0-1'
        chess_game = {"url": "https://www.chess.com/game/live/123", "rules": "chess",
                      "end_time": 1798060000, "time_class": "rapid", "pgn": pgn,
                      "white": {"username": "Alice", "result": "win"},
                      "black": {"username": "Bob", "result": "resigned"}}
        lichess_game = {"id": "abcdefgh", "variant": "standard", "status": "resign",
                        "lastMoveAt": 1798060000000, "speed": "blitz", "pgn": other_pgn,
                        "winner": "black", "players": {"white": {"user": {"name": "Bob"}},
                                                         "black": {"user": {"name": "Alice"}}}}

        def chess(route):
            if route.request.url.endswith("/games/archives"):
                route.fulfill(json={"archives": ["https://api.chess.com/pub/player/alice/games/2026/12"]})
            else:
                route.fulfill(json={"games": [chess_game, {**chess_game, "rules": "chess960"}]})

        def lichess(route):
            self.assertIn("pgnInJson=true", route.request.url)
            self.assertEqual(route.request.headers["accept"], "application/x-ndjson")
            route.fulfill(status=200, content_type="application/x-ndjson",
                          body="\n".join(json.dumps(game) for game in [lichess_game, {**lichess_game, "variant": "atomic"}]) + "\n")

        def analyse(route):
            payload = route.request.post_data_json
            requests.append(payload)
            response = game_review("ignored", "Alice")
            response.update(pgn=payload["pgn"], color=payload["color"], moves=[],
                            assessments=game_assessments(payload["pgn"]))
            route.fulfill(json=response)

        self.page.route("https://api.chess.com/pub/player/alice/games/**", chess)
        self.page.route("https://lichess.org/api/games/user/alice**", lichess)
        self.page.route("**/api/analyse-game", analyse)
        self.page.locator("#analysis-workspace-button").click()
        self.open_games()
        self.page.locator("#recent-username").fill("Alice")
        self.page.locator("#recent-games-form button").click()
        self.page.wait_for_function("document.querySelector('#recent-status').textContent.includes('Loaded 1 games')")
        self.assertIn("1 unsupported", self.page.locator("#recent-status").inner_text())
        self.assertIn("Bob", self.page.locator("#recent-game-rows").inner_text())
        self.assertEqual(self.saved_data()["profiles"], self.data["profiles"])
        self.page.set_viewport_size({"width": 390, "height": 844})
        game_button = self.page.locator("[data-recent-game]").bounding_box()
        games_list = self.page.locator(".recent-games-list").bounding_box()
        self.assertGreaterEqual(game_button["x"], games_list["x"])
        self.assertLessEqual(game_button["x"] + game_button["width"], games_list["x"] + games_list["width"])
        self.page.set_viewport_size({"width": 1280, "height": 900})
        self.page.locator("[data-recent-game]").click()
        self.page.wait_for_function("document.querySelector('#analysis-status').textContent.includes('complete')")
        self.assertEqual((requests[0]["pgn"], requests[0]["color"]), (pgn, "white"))
        self.assertTrue(self.page.locator("#analysis-focus").is_visible())
        self.assertFalse(self.page.locator("#analysis-menu").evaluate("(menu) => menu.open"))
        self.open_games()
        self.assertEqual(self.page.locator("[data-recent-game]").inner_text(), "Open review")
        self.assertEqual(self.saved_data()["gameReviews"][0]["sourceGame"],
                         {"platform": "chesscom", "id": chess_game["url"]})

        self.page.locator("#recent-platform").select_option("lichess")
        self.page.locator("#recent-username").fill("alice")
        self.page.locator("#recent-games-form button").click()
        self.page.wait_for_function("document.querySelector('#recent-status').textContent.includes('Loaded 1 games')")
        self.assertIn("black", self.page.locator("#recent-game-rows").inner_text())
        self.page.locator("[data-recent-game]").click()
        self.page.wait_for_function("document.querySelector('#analysis-status').textContent.includes('complete')")
        self.assertEqual((requests[1]["pgn"], requests[1]["color"]), (other_pgn, "black"))

        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.open_games()
        self.assertEqual(self.page.locator("#recent-username").input_value(), "alice")
        self.assertEqual(self.page.locator("[data-recent-game]").inner_text(), "Open review")
        self.page.locator("[data-recent-game]").click()
        self.assertEqual(len(requests), 2)
        self.open_games()
        self.page.locator("#recent-platform").select_option("lichess")
        self.assertEqual(self.page.locator("#recent-username").input_value(), "alice")
        self.page.locator("[data-recent-game]").click()
        self.assertEqual(len(requests), 2)
        self.assertEqual(len(self.saved_data()["gameReviews"]), 2)

    def test_recent_games_refresh_errors_preserve_previous_games_and_review_notes(self):
        pgn = '[White "Alice"]\n[Black "Bob"]\n[Result "1-0"]\n\n1. e4 e5 1-0'
        game = {"id": "game", "pgn": pgn, "color": "white", "date": "2026-12-24",
                "opponent": "Bob", "result": "Win", "speed": "rapid"}
        self.data["recentGames"] = {"chesscom": {"username": "alice", "games": [game]}}
        self.data["gameReviews"] = [game_review("review", "A")]
        write_json(Handler.data_path, self.data)
        self.page.route("https://api.chess.com/pub/player/alice/games/archives",
                        lambda route: route.fulfill(status=429, json={"error": "rate limited"}))
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.open_study()
        self.page.wait_for_selector('[data-field="whyPlayed"]')
        self.page.locator('[data-field="whyPlayed"]').fill("Unsaved thought")
        self.open_games()
        self.page.locator("#recent-games-form button").click()
        self.page.wait_for_function("document.querySelector('#recent-status').textContent.includes('429')")
        self.assertIn("Bob", self.page.locator("#recent-game-rows").inner_text())
        self.assertEqual(self.page.locator('[data-field="whyPlayed"]').input_value(), "Unsaved thought")
        self.assertEqual(self.saved_data()["recentGames"]["chesscom"]["games"], [game])
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.locator("[data-recent-game]").click()
        self.assertEqual(self.page.locator('[data-field="whyPlayed"]').input_value(), "Unsaved thought")

    def test_live_depth_and_activity_reset_for_each_position(self):
        self.data["gameReviews"] = [{
            "id": "review", "pgn": "1. e4 e5 1-0", "color": "white",
            "white": "A", "black": "B", "result": "1-0", "engine": "Test engine", "depth": 12,
            "moves": [{"fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
                       "moveNumber": 1, "played": "e4", "best": "d4", "line": "1. d4",
                       "bestEvaluation": "+50", "playedEvaluation": "+10",
                       "whyPlayed": "", "whyBetter": ""}],
        }]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.open_study()
        self.page.evaluate("""() => {
          const original = window.fetch.bind(window);
          window.fetch = (url, options) => {
            if (url !== "/api/stream-position") return original(url, options);
            return Promise.resolve(new Response(new ReadableStream({
              start(controller) {
                window.sendEngineLine = (info) => controller.enqueue(new TextEncoder().encode(JSON.stringify(info) + "\\n"));
                options.signal.addEventListener("abort", () => controller.error(new DOMException("Aborted", "AbortError")), {once: true});
              }
            }), {headers: {"Content-Type": "application/x-ndjson"}}));
          };
        }""")
        self.page.wait_for_selector(".explorer-board button")
        self.page.locator('[data-explorer="reveal"]').click()
        self.page.locator(".explorer-progress").wait_for()
        self.assertIsNone(self.page.locator(".explorer-progress").get_attribute("value"))
        self.page.evaluate("""() => {
          for (const [index, depth] of [[1, 13], [2, 12], [3, 12]]) {
            window.sendEngineLine({index, depth, move: "e2e4", moves: ["e2e4"], line: "1. e4", description: "Pawn to e4", cp: 25, mate: null});
          }
        }""")
        self.page.wait_for_function("document.querySelector('.explorer-depth').textContent === '(depth 13 / 16)'")
        self.assertEqual(self.page.locator(".explorer-line:visible").count(), 3)
        self.assertNotIn("depth", self.page.locator(".explorer-lines").inner_text())
        self.page.locator('.explorer-line[data-line="1"] [data-explorer-line]').click()
        self.page.evaluate("""() => window.sendEngineLine(
          {index: 1, depth: 14, move: "d2d4", moves: ["d2d4"], line: "1. d4", description: "Pawn to d4", cp: 30, mate: null})""")
        self.page.wait_for_function("document.querySelector('.explorer-depth').textContent === '(depth 14 / 16)'")
        self.assertIn("Pawn to e4", self.page.locator(".explorer-choice").inner_text())
        self.page.locator('[data-explorer="next"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent.includes('e4')")
        self.page.locator(".explorer-progress").wait_for()
        self.assertEqual(self.page.locator(".explorer-depth").inner_text(), "")
        self.page.evaluate("""() => window.sendEngineLine(
          {index: 1, depth: 5, move: "e7e5", moves: ["e7e5"], line: "1... e5", description: "Pawn to e5", cp: 20, mate: null})""")
        self.page.wait_for_function("document.querySelector('.explorer-depth').textContent === '(depth 5 / 16)'")
        self.page.locator('[data-explorer="stop"]').click()
        self.assertFalse(self.page.locator(".explorer-progress").is_visible())
        self.assertIn("Engine stopped", self.page.locator(".explorer-status").inner_text())

    def test_guided_positions_preserve_notes_and_play_the_game(self):
        move = {"ply": 1, "fen": "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1",
                "moveNumber": 1, "played": "e4", "best": "d4", "line": "1. d4",
                "whyPlayed": "", "whyBetter": "", "takeaways": ""}
        self.data["gameReviews"] = [{
            "id": "review", "pgn": '[Result "1-0"]\n\n1. e4 e5 2. Nf3 Nc6 1-0', "color": "white",
            "white": "A", "black": "B", "result": "1-0", "engine": "Test", "depth": 12,
            "moves": [copy.deepcopy(move), copy.deepcopy(move), copy.deepcopy(move)],
        }]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.open_study()
        self.page.wait_for_selector(".explorer-board button")
        self.assertGreater(self.page.locator(".explorer-board").bounding_box()["width"], 320)
        notes = self.page.locator(".review-notes").bounding_box()
        board = self.page.locator(".explorer-board").bounding_box()
        suggestions = self.page.locator(".game-continuation").bounding_box()
        self.assertGreaterEqual(notes["y"], board["y"] + board["height"])
        self.assertAlmostEqual(notes["x"], board["x"], delta=1)
        self.assertGreater(notes["width"], 320)
        self.assertGreater(suggestions["x"], board["x"] + board["width"])
        self.page.set_viewport_size({"width": 390, "height": 844})
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"),
                             self.page.evaluate("document.documentElement.clientWidth"))
        self.assertIn("POSITION 1 OF 3", self.page.locator(".review-heading").inner_text())
        self.assertFalse(self.page.locator(".explorer-suggestions").is_visible())
        self.page.wait_for_function("document.querySelector('.game-continuation-line').textContent === '1. e4 e5 2. Nf3 Nc6'")
        self.assertTrue(self.page.locator('[data-field="whyPlayed"]').is_visible())
        self.assertFalse(self.page.locator('[data-field="whyBetter"]').is_visible())
        self.assertTrue(self.page.locator('[data-question="previous"]').is_disabled())
        self.page.locator('[data-field="whyPlayed"]').fill("First position")
        self.page.locator('[data-position="next"]').click()
        self.assertIn("POSITION 2 OF 3", self.page.locator(".review-heading").inner_text())
        self.page.locator('[data-question="next"]').click()
        self.page.locator('[data-question="next"]').click()
        self.assertIn("Question 3 of 3", self.page.locator(".review-question-count").inner_text())
        self.assertTrue(self.page.locator('[data-question="next"]').is_disabled())
        self.page.locator('[data-field="takeaways"]').fill("Second position")
        self.page.locator('[data-position="previous"]').click()
        self.assertEqual(self.page.locator('[data-field="whyPlayed"]').input_value(), "First position")
        self.page.locator('[data-explorer="game"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent.includes('e4')")
        self.page.locator('[data-explorer="next"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent.includes('e5')")
        self.page.locator("#save-review").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent.includes('Game review saved')")
        moves = self.saved_data()["gameReviews"][0]["moves"]
        self.assertEqual((moves[0]["whyPlayed"], moves[1]["takeaways"]), ("First position", "Second position"))

    def test_keyboard_navigation_follows_selected_game_and_engine_lines(self):
        self.data["gameReviews"] = [game_review("review", "A")]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")

        def stream(route):
            payload = route.request.post_data_json
            lines = [
                ("d2d4", ["d2d4", "d7d5", "c2c4"], "1. d4 d5 2. c4"),
                ("g1f3", ["g1f3", "d7d5"], "1. Nf3 d5"),
                ("c2c4", ["c2c4", "e7e5"], "1. c4 e5"),
            ]
            records = [
                {"index": i, "depth": 16, "move": move, "moves": moves, "line": line,
                 "description": f"Option {i}", "cp": 25, "mate": None}
                for i, (move, moves, line) in enumerate(lines, 1)
            ]
            if not payload["moves"]:
                records.extend([
                    {"type": "played", "depth": 16, "move": "e2e4", "moves": ["e2e4", "c7c5", "g1f3"],
                     "line": "1. e4 c5 2. Nf3", "cp": 10, "mate": None},
                    {"type": "after", "depth": 16, "cp": 5, "mate": None},
                ])
            records.append({"complete": True, "depth": 16})
            route.fulfill(status=200, content_type="application/x-ndjson",
                          body="".join(json.dumps(item) + "\n" for item in records))

        def expect_history(value):
            self.page.wait_for_function(
                r"(value) => document.querySelector('.explorer-history').textContent.replace(/\d+\.+ /g, '') === value",
                arg=value)

        self.page.route("**/api/stream-position", stream)
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.open_study()
        self.page.wait_for_function("document.querySelector('.game-continuation-line').textContent === '1. e4 e5'")
        self.page.locator('[data-explorer="game"]').click()
        expect_history("Exploring: e4")
        self.page.keyboard.press("ArrowRight")
        expect_history("Exploring: e4 e5")
        self.page.keyboard.press("ArrowLeft")
        expect_history("Exploring: e4")
        self.page.keyboard.press("ArrowLeft")
        expect_history("Starting position")
        self.page.keyboard.press("ArrowRight")
        expect_history("Exploring: e4")
        self.page.locator('[data-explorer="reset"]').click()
        expect_history("Starting position")
        self.page.locator('[data-explorer="reveal"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-status').textContent === 'Analysis complete'")

        for index, first, second in ((1, "d4", "d5"), (2, "Nf3", "d5"), (3, "c4", "e5")):
            with self.subTest(line=index):
                self.page.locator(f'[data-line="{index}"] [data-explorer-line]').click()
                self.page.keyboard.press("ArrowRight")
                expect_history(f"Exploring: {first}")
                self.page.keyboard.press("ArrowRight")
                expect_history(f"Exploring: {first} {second}")
                self.page.keyboard.press("ArrowLeft")
                expect_history(f"Exploring: {first}")
                self.page.keyboard.press("ArrowRight")
                expect_history(f"Exploring: {first} {second}")
                self.page.locator('[data-explorer="reset"]').click()
                expect_history("Starting position")
                self.page.wait_for_function("document.querySelector('.explorer-status').textContent === 'Analysis complete'")

        self.page.locator(".played-result summary").click()
        self.page.locator('[data-explorer="played-line"]').click()
        self.page.keyboard.press("ArrowRight")
        expect_history("Exploring: e4")
        self.page.keyboard.press("ArrowRight")
        expect_history("Exploring: e4 c5")
        self.page.keyboard.press("ArrowLeft")
        expect_history("Exploring: e4")
        self.page.keyboard.press("ArrowRight")
        expect_history("Exploring: e4 c5")
        note = self.page.locator('[data-field="whyPlayed"]')
        note.fill("abc")
        note.press("ArrowLeft")
        self.assertEqual(note.evaluate("(element) => element.selectionStart"), 2)
        expect_history("Exploring: e4 c5")

        self.page.locator('[data-explorer="reset"]').click()
        expect_history("Starting position")
        self.page.wait_for_function("document.querySelector('.explorer-status').textContent === 'Analysis complete'")
        self.page.locator('[data-line="1"] summary').click()
        self.page.get_by_role("button", name="Play through d5").click()
        expect_history("Exploring: d4 d5")
        self.page.keyboard.press("ArrowLeft")
        expect_history("Exploring: d4")
        self.page.keyboard.press("ArrowRight")
        expect_history("Exploring: d4 d5")
        self.page.keyboard.press("ArrowRight")
        expect_history("Exploring: d4 d5 c4")

    def test_compare_game_and_played_move_engine_continuations(self):
        self.data["gameReviews"] = [game_review("review", "A")]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.open_study()

        def stream(route):
            payload = route.request.post_data_json
            info = {"index": 1, "depth": 16, "move": "d2d4", "moves": ["d2d4", "d7d5", "c2c4"],
                    "line": "1. d4 d5 2. c4", "description": "Pawn to d4", "cp": 20, "mate": None}
            if payload["moves"] == ["e2e4"]:
                info.update(move="c7c5", moves=["c7c5", "g1f3"], line="1...c5 2. Nf3")
            played = {"type": "played", "depth": 16, "move": "e2e4", "moves": ["e2e4", "c7c5"],
                      "line": "1. e4 c5", "cp": 10, "mate": None}
            after = {"type": "after", "depth": 16, "cp": 5, "mate": None}
            records = [info] + ([played, after] if not payload["moves"] else []) + [{"complete": True, "depth": 16}]
            route.fulfill(status=200, content_type="application/x-ndjson",
                          body="".join(json.dumps(item) + "\n" for item in records))

        self.page.route("**/api/stream-position", stream)
        self.page.wait_for_function("document.querySelector('.game-continuation-line').textContent === '1. e4 e5'")
        self.page.locator('[data-explorer="reveal"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-status').textContent === 'Analysis complete'")
        self.page.locator('[data-line="1"] summary').click()
        self.page.get_by_role("button", name="Play through d5").click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent === 'Exploring: 1. d4 d5'")
        self.assertIn("black pawn", self.page.locator('[data-square="d5"]').get_attribute("aria-label"))
        self.page.locator('[data-explorer="next"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent === 'Exploring: 1. d4 d5 2. c4'")
        self.page.locator('[data-explorer="back"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent === 'Exploring: 1. d4 d5'")
        self.page.locator('[data-explorer="back"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent === 'Exploring: 1. d4'")
        self.page.locator('[data-explorer="reset"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-status').textContent === 'Analysis complete'")
        self.page.locator(".played-result summary").click()
        self.assertEqual(self.page.locator(".played-line").inner_text(), "1. e4 c5")
        self.page.get_by_role("button", name="Play through c5").click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent === 'Exploring: 1. e4 c5'")
        self.page.locator('[data-explorer="reset"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-status').textContent === 'Analysis complete'")
        if not self.page.locator(".played-result details").evaluate("(details) => details.open"):
            self.page.locator(".played-result summary").click()
        self.page.locator('[data-explorer="played-line"]').click()
        self.page.locator('[data-explorer="next"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent.includes('e4')")
        self.page.wait_for_function("document.querySelector('.explorer-status').textContent === 'Analysis complete'")
        if not self.page.locator('[data-line="1"] details').evaluate("(details) => details.open"):
            self.page.locator('[data-line="1"] summary').click()
        self.page.get_by_role("button", name="Play through Nf3").click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent === 'Exploring: 1. e4 c5 2. Nf3'")
        self.assertIn("white knight", self.page.locator('[data-square="f3"]').get_attribute("aria-label"))
        self.page.locator('[data-explorer="back"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent === 'Exploring: 1. e4 c5'")
        self.page.locator('[data-explorer="game"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent === 'Exploring: 1. e4'")
        self.page.locator('[data-explorer="next"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent.includes('e5')")

    def test_analysis_with_no_qualifying_moves_is_saved_and_explained(self):
        self.data["analysisSettings"] = {"explorerDepth": 18}
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        response = {**game_review("ignored", "A"), "moves": [], "depth": 18}
        response["assessments"] = game_assessments(response["pgn"])
        requests = []
        def analyze(route):
            requests.append(route.request.post_data_json)
            route.fulfill(json=response)

        self.page.route("**/api/analyse-game", analyze)
        self.page.locator("#analysis-workspace-button").click()
        self.open_games()
        self.page.locator("#analysis-import summary").click()
        self.page.locator("#analysis-pgn").fill(response["pgn"])
        self.page.locator("#analysis-form button").click()
        self.page.wait_for_function("document.querySelector('#analysis-status').textContent.includes('complete')")
        self.assertEqual(requests[0]["depth"], 18)
        self.show_engine_results()
        self.assertIn("No significant evaluation drops found at depth 18", self.page.locator("#analysis-review").inner_text())
        self.assertEqual(self.saved_data()["gameReviews"][0]["moves"], [])
        self.assertTrue(self.page.locator("#delete-review").is_enabled())

    def test_explorer_board_square_sizes_and_coordinates(self):
        move = {"fen": "7k/8/8/8/8/8/P7/7K w - - 0 1", "moveNumber": 1,
                "played": "a3", "best": "a4", "line": "1. a4", "whyPlayed": "", "whyBetter": ""}
        self.data["gameReviews"] = [
            {"id": color, "pgn": "1. a3 1-0", "color": color, "white": "A", "black": "B",
             "result": "1-0", "engine": "Test", "depth": 12, "moves": [copy.deepcopy(move)]}
            for color in ("white", "black")
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()

        for color, ranks, files, top_left, bottom_right in (
            ("white", list("87654321"), list("abcdefgh"), "a8", "h1"),
            ("black", list("12345678"), list("hgfedcba"), "h1", "a8"),
        ):
            with self.subTest(color=color):
                self.select_review(color)
                self.open_study()
                self.page.wait_for_selector(".explorer-board button")
                for width in (1280, 390):
                    self.page.set_viewport_size({"width": width, "height": 844})
                    board = self.page.locator(".explorer-board")
                    dimensions = board.locator("button").evaluate_all(
                        "(buttons) => buttons.map((button) => { const r = button.getBoundingClientRect(); return [r.width, r.height]; })"
                    )
                    self.assertEqual(len(dimensions), 64)
                    for square_width, square_height in dimensions:
                        self.assertAlmostEqual(square_width, board.bounding_box()["width"] / 8, delta=0.1)
                        self.assertAlmostEqual(square_height, square_width, delta=0.1)
                buttons = board.locator("button")
                self.assertEqual(buttons.first.get_attribute("data-square"), top_left)
                self.assertEqual(buttons.last.get_attribute("data-square"), bottom_right)
                self.assertEqual(board.locator(".board-rank").all_text_contents(), ranks)
                self.assertEqual(board.locator(".board-file").all_text_contents(), files)

        self.page.locator('[data-square="a2"]').click()
        self.page.locator('[data-square="a3"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent.includes('a3')")

    def test_interface_theme_persists_and_follows_system(self):
        self.page.emulate_media(color_scheme="dark")
        self.page.locator("#settings-workspace-button").click()
        theme = self.page.get_by_role("group", name="Colour theme")
        self.assertEqual(theme.get_by_role("radio").count(), 3)
        self.assertTrue(theme.get_by_role("radio", name="Light").is_checked())
        self.page.set_viewport_size({"width": 320, "height": 844})
        bounds = [theme.get_by_text(name, exact=True).bounding_box() for name in ("Light", "Dark", "System")]
        self.assertTrue(all(box is not None and 0 <= box["x"] and box["x"] + box["width"] <= 320 for box in bounds))
        self.assertEqual(len({box["y"] for box in bounds}), 1)
        active = theme.get_by_text("Light", exact=True).evaluate("(el) => getComputedStyle(el).backgroundColor")
        inactive = theme.get_by_text("Dark", exact=True).evaluate("(el) => getComputedStyle(el).backgroundColor")
        self.assertNotEqual(active, inactive)
        self.page.set_viewport_size({"width": 1280, "height": 720})
        self.assertEqual(self.page.locator("html").get_attribute("data-theme"), "light")
        theme.get_by_text("Dark", exact=True).click()
        self.page.wait_for_function("document.documentElement.dataset.theme === 'dark'")
        self.assertEqual(self.saved_data()["interfaceTheme"], "dark")
        self.page.reload()
        self.page.locator("#settings-workspace-button").click()
        self.assertTrue(theme.get_by_role("radio", name="Dark").is_checked())
        self.assertEqual(self.page.locator("html").get_attribute("data-theme"), "dark")
        self.page.emulate_media(color_scheme="light")
        self.assertEqual(self.page.locator("html").get_attribute("data-theme"), "dark")
        theme.get_by_text("System", exact=True).click()
        self.page.wait_for_function("document.documentElement.dataset.theme === 'light'")
        self.assertEqual(self.saved_data()["interfaceTheme"], "system")
        self.page.emulate_media(color_scheme="dark")
        self.page.wait_for_function("document.documentElement.dataset.theme === 'dark'")
        self.page.reload()
        self.page.locator("#settings-workspace-button").click()
        self.assertTrue(theme.get_by_role("radio", name="System").is_checked())
        self.assertEqual(self.page.locator("html").get_attribute("data-theme"), "dark")
        self.page.locator("#tracker-workspace-button").click()
        with self.page.expect_download() as backup_event:
            self.page.locator("#backup-button").click()
        with open(backup_event.value.path(), encoding="utf-8") as file:
            self.assertEqual(json.load(file)["interfaceTheme"], "system")
        self.page.locator("#settings-workspace-button").click()
        theme.get_by_text("Light", exact=True).click()
        self.page.wait_for_function("document.documentElement.dataset.theme === 'light'")
        self.page.locator("#tracker-workspace-button").click()
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.locator("#backup-file").set_input_files(backup_event.value.path())
        self.page.wait_for_function("document.documentElement.dataset.theme === 'dark'")
        self.page.locator("#settings-workspace-button").click()
        self.assertTrue(theme.get_by_role("radio", name="System").is_checked())
        invalid = copy.deepcopy(self.saved_data())
        invalid["interfaceTheme"] = "sepia"
        self.assertIn("invalid interface theme", self.page.evaluate(
            "(data) => { try { validateData(data); return 'valid'; } catch (e) { return e.message; } }", invalid))
        self.page.route("**/api/data", lambda route: route.fulfill(status=500, json={"error": "Storage unavailable"}), times=1)
        theme.get_by_text("Light", exact=True).click()
        self.page.get_by_text("Could not save interface theme: Storage unavailable", exact=True).wait_for()
        self.assertTrue(theme.get_by_role("radio", name="System").is_checked())
        self.assertEqual(self.page.locator("html").get_attribute("data-theme"), "dark")
        self.assertEqual(self.saved_data()["interfaceTheme"], "system")
        theme.get_by_role("radio", name="System").focus()
        self.page.keyboard.press("ArrowLeft")
        self.page.wait_for_function("document.querySelector('#interface-theme input[value=dark]').checked && !document.querySelector('#interface-theme').disabled && document.documentElement.dataset.theme === 'dark'")
        self.assertEqual(self.saved_data()["interfaceTheme"], "dark")
        self.assertTrue(theme.get_by_role("radio", name="Dark").evaluate("(el) => document.activeElement === el"))

    def test_dark_theme_keeps_puzzle_and_navigation_readable(self):
        self.data["interfaceTheme"] = "dark"
        self.data["gameReviews"] = [game_review("review", "Alice")]
        self.data["customPuzzles"] = [{
            "id": "one", "name": "One", "fen": chess.STARTING_FEN, "source": "Saved position",
            "text": "1. e4", "lines": [[{"uci": "e2e4", "san": "e4", "marked": False}]],
        }]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.locator("#tactics-custom").click()
        self.page.locator('[data-custom-open="one"]').click()
        self.page.locator("#custom-practice-board button").first.wait_for()
        contrast = """([text, background]) => {
          const rgb = (selector, property) => getComputedStyle(document.querySelector(selector))[property]
            .match(/\\d+/g).slice(0, 3).map(Number);
          const luminance = (values) => values.map((value) => {
            const channel = value / 255;
            return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
          }).reduce((sum, channel, index) => sum + channel * [0.2126, 0.7152, 0.0722][index], 0);
          const a = luminance(rgb(text, "color")), b = luminance(rgb(background, "backgroundColor"));
          return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
        }"""
        for text, background in (("#custom-practice-title", "#custom-practice"),
                                 ("#custom-practice-turn", "#custom-practice"),
                                 ('[data-custom-action="check"]', '[data-custom-action="check"]'),
                                 ('[data-custom-action="reset"]', '[data-custom-action="reset"]'),
                                 (".tracker-subnav .tab.active", "#tactics-nav")):
            self.assertGreaterEqual(self.page.evaluate(contrast, [text, background]), 4.5, text)
        self.assertEqual(self.page.locator("#custom-practice-board .light").first.evaluate(
            "(el) => getComputedStyle(el).backgroundColor"), "rgb(223, 196, 160)")
        self.page.locator("#custom-practice-close").click()
        self.assertGreaterEqual(self.page.evaluate(contrast, ['.chess-refresh-info summary', '.card']), 4.5)
        self.page.locator("#home-workspace-button").click()
        self.assertGreaterEqual(self.page.evaluate(contrast, [".home-card h3", ".home-card"]), 4.5)
        self.page.locator("#analysis-workspace-button").click()
        self.assertGreaterEqual(self.page.evaluate(contrast, [".recent-games-list th", ".recent-games-list th"]), 4.5)
        self.assertGreaterEqual(self.page.evaluate(contrast, [".analysis-resource span", ".analysis-menu-panel"]), 4.5)
        self.select_review("review")
        self.page.wait_for_selector("#game-replay-moves")
        switch = self.page.get_by_role("switch", name="Engine")
        off = switch.evaluate("(el) => getComputedStyle(el).backgroundColor")
        switch.check()
        self.assertNotEqual(switch.evaluate("(el) => getComputedStyle(el).backgroundColor"), off)

    def test_explorer_depth_setting_and_black_evaluation(self):
        self.data["gameReviews"] = [{
            "id": "review", "pgn": "1. e4 e5 1-0", "color": "black",
            "white": "A", "black": "B", "result": "1-0", "engine": "Test", "depth": 12,
            "moves": [{"ply": 2, "fen": "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1",
                       "moveNumber": 1, "played": "e5", "best": "e5", "line": "1... e5",
                       "whyPlayed": "", "whyBetter": ""}],
        }]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#settings-workspace-button").click()
        self.assertTrue(self.page.locator("#settings-workspace").is_visible())
        self.assertFalse(self.page.locator("#game-analysis").is_visible())
        self.assertEqual(self.page.locator("#explorer-depth-setting").input_value(), "16")
        self.page.locator("#explorer-depth-setting").fill("18")
        self.page.locator("#analysis-settings-form button").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent.includes('settings saved')")
        self.assertEqual(self.saved_data()["analysisSettings"]["explorerDepth"], 18)
        requests = []

        def line(route):
            requests.append(route.request.post_data_json)
            info = {"index": 1, "depth": 18, "move": "e7e5", "moves": ["e7e5"],
                    "line": "1... e5", "description": "Pawn from e7 to e5", "cp": -125, "mate": None}
            route.fulfill(status=200, content_type="application/x-ndjson",
                          body="".join(json.dumps(item) + "\n" for item in
                                       (info, {**info, "type": "played"},
                                        {"type": "after", "depth": 18, "cp": -100, "mate": None},
                                        {"complete": True, "depth": 18})))

        self.page.route("**/api/stream-position", line)
        self.page.locator("#analysis-workspace-button").click()
        self.select_review("review")
        self.open_study()
        self.page.wait_for_selector(".explorer-board button")
        self.page.locator('[data-explorer="reveal"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-status').textContent === 'Analysis complete'")
        self.assertEqual(requests[-1]["depth"], 18)
        self.assertIn("Advantage for you (+1.25)", self.page.locator(".explorer-line").first.inner_text())
        self.assertFalse(self.page.locator(".explorer-progress").is_visible())
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#settings-workspace-button").click()
        self.assertEqual(self.page.locator("#explorer-depth-setting").input_value(), "18")

    def test_move_comparisons_use_player_perspective_and_matching_depth(self):
        self.data["gameReviews"] = [
            {"id": color, "pgn": "1. e4 e5 1-0", "color": color, "white": "A", "black": "B",
             "result": "1-0", "engine": "Test", "depth": 12,
             "moves": [{"ply": ply, "fen": fen, "moveNumber": 1, "played": played, "best": "d4",
                        "line": "", "whyPlayed": "", "whyBetter": ""}]}
            for color, ply, fen, played in (
                ("white", 1, "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1", "e4"),
                ("black", 2, "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1", "e5"),
            )
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator("#analysis-workspace-button").click()
        mode = ["numeric"]
        requests = []

        def stream(route):
            payload = route.request.post_data_json
            requests.append(payload)
            sign = 1 if payload["fen"].split()[1] == "w" else -1
            records = []
            for index, cp in enumerate((100, 30, -50), 1):
                is_match = mode[0] == f"rank-{index}" or (mode[0] == "stale" and index == 3)
                move = "e2e4" if is_match else ("g1f3" if index == 2 else "d2d4")
                info = {"index": index, "depth": 15 if mode[0] == "stale" and index == 3 else 16,
                        "move": move, "moves": [move],
                        "line": "1. d4", "description": f"Option {index}", "cp": cp * sign, "mate": None}
                if mode[0] == "mate" and index < 3:
                    info.update(cp=None, mate=(3 if index == 1 else 5) * sign,
                                mateWinner="white" if sign == 1 else "black")
                records.append(info)
            played = {"type": "played", "depth": 15 if mode[0] == "mismatch" else 16,
                      "move": "e2e4", "cp": -20 * sign, "mate": None}
            if mode[0] == "mate":
                played.update(cp=None, mate=2 * sign, mateWinner="white" if sign == 1 else "black")
            after = {"type": "after", "depth": 15 if mode[0] == "mismatch" else 16,
                     "cp": -35 * sign, "mate": None}
            if mode[0] == "mate":
                after.update(cp=None, mate=-2 * sign, mateWinner="black" if sign == 1 else "white")
            if not payload["moves"]:
                records.append(played)
                if mode[0] == "error":
                    records.append({"error": "Evaluation failed"})
                elif mode[0] != "missing":
                    records.append(after)
            records.append({"complete": True, "depth": 16})
            route.fulfill(status=200, content_type="application/x-ndjson",
                          body="".join(json.dumps(item) + "\n" for item in records))

        self.page.route("**/api/stream-position", stream)
        for color in ("white", "black"):
            with self.subTest(color=color):
                mode[0] = "numeric"
                self.select_review(color)
                self.open_study()
                self.page.wait_for_selector(".explorer-board button")
                self.assertFalse(self.page.locator(".explorer-suggestions").is_visible())
                self.assertTrue(self.page.locator(".played-rank").is_hidden())
                self.assertTrue(self.page.locator(".played-change").is_hidden())
                self.page.locator('[data-explorer="reveal"]').click()
                self.page.wait_for_function("document.querySelector('.explorer-status').textContent === 'Analysis complete'")
                self.assertEqual(requests[-1]["played"], "e4" if color == "white" else "e5")
                self.assertIn("(-0.20)", self.page.locator(".played-evaluation").inner_text())
                self.assertIn("(+1.00)", self.page.locator('[data-line="1"] .line-evaluation').inner_text())
                self.assertIn("(+0.30)", self.page.locator('[data-line="2"] .line-evaluation').inner_text())
                self.assertIn("(-0.50)", self.page.locator('[data-line="3"] .line-evaluation').inner_text())
                self.assertIn("1.20 pawns worse for you", self.page.locator(".played-comparison").inner_text())
                self.assertIn("0.70 pawns worse for you", self.page.locator('[data-line="2"] .line-comparison').inner_text())
                self.assertIn("1.50 pawns worse for you", self.page.locator('[data-line="3"] .line-comparison').inner_text())
                self.assertIn("+1.00 → -0.35", self.page.locator(".played-change").inner_text())
                self.assertIn("Change: -1.35 pawns", self.page.locator(".played-change").inner_text())
                self.assertTrue(self.page.locator(".played-rank").is_hidden())

                for rank, label in ((1, "1st"), (2, "2nd"), (3, "3rd")):
                    mode[0] = f"rank-{rank}"
                    self.page.locator('[data-explorer="restart"]').click()
                    self.page.wait_for_function(
                        f"document.querySelector('.played-rank').textContent.includes('{label} choice')")
                self.page.locator('[data-explorer="reveal"]').click()
                self.assertTrue(self.page.locator(".played-rank").is_hidden())
                self.assertTrue(self.page.locator(".played-change").is_hidden())
                self.page.locator('[data-explorer="reveal"]').click()
                self.page.wait_for_function("document.querySelector('.explorer-status').textContent === 'Analysis complete'")
                mode[0] = "stale"
                self.page.locator('[data-explorer="restart"]').click()
                self.page.wait_for_function("document.querySelector('.explorer-status').textContent === 'Analysis complete'")
                self.assertTrue(self.page.locator(".played-rank").is_hidden())

                mode[0] = "mismatch"
                self.page.locator('[data-explorer="restart"]').click()
                self.page.wait_for_function("document.querySelector('.played-comparison').textContent.includes('different search levels')")
                self.assertNotIn("pawns worse", self.page.locator(".played-comparison").inner_text())
                self.assertIn("different search levels", self.page.locator(".played-change").inner_text())

                mode[0] = "mate"
                self.page.locator('[data-explorer="restart"]').click()
                self.page.wait_for_function("document.querySelector('.played-comparison').textContent.includes('faster')")
                self.assertIn("Mate for you in 2 (+M2)", self.page.locator(".played-evaluation").inner_text())
                self.assertIn("Mate for you in 3 (+M3)", self.page.locator('[data-line="1"] .line-evaluation').inner_text())
                self.assertIn("Mate for you in 5 (+M5)", self.page.locator('[data-line="2"] .line-evaluation').inner_text())
                self.assertIn("1 move faster", self.page.locator(".played-comparison").inner_text())
                self.assertIn("2 moves slower", self.page.locator('[data-line="2"] .line-comparison').inner_text())
                self.assertIn("cannot be compared in pawns", self.page.locator('[data-line="3"] .line-comparison').inner_text())
                self.assertIn("+M3 → -M2", self.page.locator(".played-change").inner_text())
                self.assertIn("Mate scores are not pawn values", self.page.locator(".played-change").inner_text())

                for failure in ("missing", "error"):
                    mode[0] = failure
                    self.page.locator('[data-explorer="restart"]').click()
                    self.page.wait_for_function("document.querySelector('.explorer-status').textContent.includes('Analysis failed')")
                    self.assertIn("Evaluation change unavailable", self.page.locator(".played-change").inner_text())

        mode[0] = "numeric"

        for color in ("white", "black"):
            for winner in ("white", "black"):
                for distance in (0, 5):
                    with self.subTest(color=color, winner=winner, distance=distance):
                        score = {"cp": None, "mate": distance if winner == "white" else -distance,
                                 "mateWinner": winner}
                        label = self.page.evaluate("([score, color]) => evaluationLabel(score, color)", [score, color])
                        side = "for you" if winner == color else "against you"
                        sign = "+" if winner == color else "-"
                        expected = f"Checkmate {side}" if distance == 0 else f"Mate {side} in {distance}"
                        self.assertEqual(label, f"{expected} ({sign}M{distance})")

        self.page.locator('[data-square="e7"]').click()
        self.page.locator('[data-square="e5"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-history').textContent.includes('e5')")
        self.page.wait_for_function("document.querySelector('.explorer-status').textContent === 'Analysis complete'")
        self.assertFalse(self.page.locator(".played-result").is_visible())
        self.assertNotIn("played", requests[-1])
        self.page.locator('[data-explorer="reset"]').click()
        self.page.wait_for_function("document.querySelector('.explorer-status').textContent === 'Analysis complete'")
        self.assertTrue(self.page.locator(".played-result").is_visible())
        self.assertEqual(requests[-1]["played"], "e5")

    def test_analysis_reports_missing_engine(self):
        self.page.locator("#analysis-workspace-button").click()
        self.open_games()
        self.page.locator("#analysis-import summary").click()
        self.page.locator("#analysis-pgn").fill('[Result "1-0"]\n\n1. e4 e5 1-0')
        self.page.locator("#analysis-form button").click()
        self.page.wait_for_function("document.querySelector('#analysis-status').textContent.includes('Stockfish was not found')")
        self.assertEqual(self.saved_data(), self.data)

    def test_analysis_explains_fen_without_game_moves(self):
        fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        self.page.locator("#analysis-workspace-button").click()
        self.open_games()
        self.page.locator("#analysis-import summary").click()
        self.page.locator("#analysis-pgn").fill(fen)
        self.page.locator("#analysis-form button").click()
        self.page.wait_for_function("document.querySelector('#analysis-status').textContent.includes('FEN position, not a game')")
        self.assertIn("PGN", self.page.locator("#analysis-status").inner_text())
        self.assertEqual(self.page.locator("#analysis-pgn").input_value(), fen)
        self.assertEqual(self.saved_data(), self.data)

    def test_clearing_legacy_motif_and_missing_maximum(self):
        exercise = self.data["sets"][0]["exercises"][0]
        exercise.update(note="Fork", score=1, maximum=None)
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.select_option("#cycle-select", "1")
        self.page.locator('[data-tab="motifs"]').click()
        self.assertIn("100.0%", self.page.locator("#motif-analysis-rows").inner_text())
        self.page.locator('[data-tab="training"]').click()
        self.page.locator(".motif-trigger").click()
        self.page.locator('.motif-options input[value="Fork"]').uncheck()
        self.page.locator("#save-exercises").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent === 'Exercises saved locally.'")
        self.assertEqual(self.saved_data()["sets"][0]["motifs"]["1"], [])
        self.assertEqual(self.saved_data()["sets"][0]["exercises"][0]["note"], "Fork")
        self.page.locator('[data-tab="motifs"]').click()
        self.assertIn("No scored exercises", self.page.locator("#motif-analysis-rows").inner_text())
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.select_option("#cycle-select", "1")
        self.page.locator(".motif-trigger").click()
        self.assertFalse(self.page.locator('.motif-options input[value="Fork"]').is_checked())

    def test_unsaved_motif_edits_are_protected_and_custom_text_requires_adding(self):
        self.page.locator(".motif-trigger").click()
        self.page.locator(".custom-motif").fill("New theme")
        self.page.locator("#save-exercises").click()
        self.assertIn("add or clear the custom motif", self.page.locator("#notice").inner_text())
        self.assertEqual(self.saved_data(), self.data)
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        self.page.select_option("#cycle-select", "2")
        self.assertEqual(self.page.locator("#cycle-select").input_value(), "1")
        self.assertEqual(self.page.locator(".custom-motif").input_value(), "New theme")

    def test_puzzle_countdown_expires_at_five_minutes_and_saves_without_scoring(self):
        self.page.clock.install()
        button = self.page.locator(".timer-button")
        seconds = self.page.locator('[data-field="seconds"]')
        display = self.page.locator(".timer-remaining")
        self.assertEqual(self.page.locator("#puzzle-limit").input_value(), "5")
        button.click()
        self.assertEqual(display.inner_text(), "5:00 left")
        self.assertTrue(seconds.evaluate("(input) => input.readOnly"))
        self.assertTrue(self.page.locator("#puzzle-limit").is_disabled())
        self.page.clock.fast_forward(299750)
        self.assertEqual(display.inner_text(), "0:01 left")
        self.assertEqual(button.inner_text(), "Stop")
        self.page.clock.run_for(250)
        self.assertEqual(seconds.input_value(), "300")
        self.assertEqual(display.inner_text(), "0:00 - Time up")
        self.assertEqual(button.inner_text(), "Start")
        self.assertFalse(seconds.evaluate("(input) => input.readOnly"))
        self.assertTrue(self.page.locator("#puzzle-limit").is_enabled())
        self.assertEqual(self.page.locator('[data-field="result"]').input_value(), "")
        self.assertEqual(self.saved_data(), self.data)
        self.page.locator("#save-exercises").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent === 'Exercises saved locally.'")
        saved = self.saved_data()["sets"][0]["exercises"][0]
        self.assertEqual(saved["seconds"], 300)
        self.assertIsNone(saved["score"])
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.assertEqual(seconds.input_value(), "300")
        self.assertEqual(self.page.locator("#puzzle-limit").input_value(), "5")

    def test_alarm_scheduled_for_deadline_and_cancelled_when_stopped(self):
        self.page.clock.install()
        self.page.locator("#puzzle-limit").fill("2")
        self.page.evaluate("""() => {
          window.alarmEvents = [];
          window.AudioContext = class {
            constructor() { this.state = "running"; this.currentTime = 10; this.destination = {}; }
            createOscillator() {
              return {frequency: {}, connect() {}, disconnect() {},
                start(time) { window.alarmEvents.push(["start", time]); },
                stop(time) { window.alarmEvents.push(["stop", time === undefined ? null : time]); }};
            }
            createGain() { return {gain: {setValueAtTime() {}, exponentialRampToValueAtTime() {}},
              connect() {}, disconnect() {}}; }
          };
        }""")
        button = self.page.locator(".timer-button")
        button.click()
        self.page.wait_for_function("window.alarmEvents.length === 2")
        events = self.page.evaluate("window.alarmEvents")
        self.assertAlmostEqual(events[0][1], 130, delta=0.1)
        self.assertAlmostEqual(events[1][1], 131, delta=0.1)
        with self.page.expect_popup() as popup:
            self.page.evaluate("window.open('about:blank', '_blank')")
        other_tab = popup.value
        try:
            other_tab.goto("about:blank")
            other_tab.bring_to_front()
            self.page.clock.run_for(10000)
            self.assertEqual(len(self.page.evaluate("window.alarmEvents")), 2)
            button.click()
            self.assertEqual(self.page.evaluate("window.alarmEvents.at(-1)"), ["stop", None])
            self.page.clock.run_for(120000)
            self.assertEqual(len(self.page.evaluate("window.alarmEvents")), 3)
            button.click()
            self.page.wait_for_function("window.alarmEvents.length === 5")
            self.assertAlmostEqual(self.page.evaluate("window.alarmEvents[3][1]"), 120, delta=0.1)
            self.page.clock.fast_forward(110000)
            self.assertEqual(self.page.locator(".timer-remaining").inner_text(), "0:00 - Time up")
            self.assertEqual(len(self.page.evaluate("window.alarmEvents")), 5)
        finally:
            other_tab.close()

    def test_real_audio_alarm_finishes_in_another_tab(self):
        self.page.locator("#puzzle-limit").fill("2")
        self.page.evaluate("""() => {
          window.alarmEnded = false;
          const create = AudioContext.prototype.createOscillator;
          AudioContext.prototype.createOscillator = function() {
            const oscillator = create.call(this);
            oscillator.addEventListener("ended", () => { window.alarmEnded = true; });
            return oscillator;
          };
        }""")
        self.page.locator('[data-field="seconds"]').fill("119")
        self.page.locator(".timer-button").click()
        with self.page.expect_popup() as popup:
            self.page.evaluate("window.open('about:blank', '_blank')")
        other_tab = popup.value
        try:
            other_tab.bring_to_front()
            self.page.wait_for_function("window.alarmEnded", timeout=10000)
            self.assertEqual(self.page.locator(".timer-remaining").inner_text(), "0:00 - Time up")
        finally:
            other_tab.close()

    def test_unavailable_audio_warns_without_blocking_timer(self):
        self.page.clock.install()
        self.page.locator("#puzzle-limit").fill("2")
        self.page.evaluate("""() => {
          window.AudioContext = class {
            constructor() { this.state = "suspended"; }
            resume() { return Promise.reject(new Error("Audio blocked")); }
          };
        }""")
        self.page.locator(".timer-button").click()
        self.page.wait_for_function("document.querySelector('#notice').textContent.includes('Sound alert unavailable')")
        self.assertEqual(self.page.locator(".timer-button").inner_text(), "Stop")
        self.page.clock.fast_forward(120000)
        self.assertEqual(self.page.locator('[data-field="seconds"]').input_value(), "120")
        self.assertIn("Time is up", self.page.locator("#notice").inner_text())

    def test_puzzle_timer_resumes_and_caps_delayed_updates_at_adjusted_limit(self):
        self.page.clock.install()
        self.page.locator("#puzzle-limit").fill("1")
        seconds = self.page.locator('[data-field="seconds"]')
        seconds.fill("10")
        button = self.page.locator(".timer-button")
        button.click()
        self.assertEqual(self.page.locator(".timer-remaining").inner_text(), "0:50 left")
        self.page.clock.run_for(5000)
        button.click()
        self.assertEqual(seconds.input_value(), "15")
        self.page.clock.run_for(10000)
        self.assertEqual(seconds.input_value(), "15")
        button.click()
        self.assertEqual(self.page.locator(".timer-remaining").inner_text(), "0:45 left")
        self.page.clock.fast_forward(180000)
        self.assertEqual(seconds.input_value(), "60")
        self.assertEqual(button.inner_text(), "Start")
        self.assertIn("Time is up for exercise 1", self.page.locator("#notice").inner_text())
        self.page.clock.run_for(1000)
        self.assertEqual(seconds.input_value(), "60")
        button.click()
        self.assertIn("has reached the puzzle limit", self.page.locator("#notice").inner_text())
        self.page.locator("#puzzle-limit").fill("2")
        button.click()
        self.assertEqual(self.page.locator(".timer-remaining").inner_text(), "1:00 left")
        button.click()

    def test_puzzle_timer_rejects_invalid_limits_without_changing_solve_time(self):
        limit = self.page.locator("#puzzle-limit")
        seconds = self.page.locator('[data-field="seconds"]')
        seconds.fill("17")
        for value in ("", "0", "-1", "1.5"):
            limit.fill(value)
            self.page.locator(".timer-button").click()
            self.assertFalse(self.page.locator("#notice").is_hidden())
            self.assertEqual(self.page.locator(".timer-button").inner_text(), "Start")
            self.assertEqual(seconds.input_value(), "17")
            self.assertFalse(seconds.evaluate("(input) => input.readOnly"))
            self.assertTrue(limit.is_enabled())
        self.assertEqual(self.saved_data(), self.data)

    def test_active_puzzle_timer_blocks_other_timers_navigation_and_saving(self):
        selected = self.data["sets"][0]
        selected["last"] = 2
        selected["exercises"].append({**selected["exercises"][0], "position": 2})
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.locator(".timer-button").first.click()
        self.page.locator(".timer-button").nth(1).click()
        self.assertIn("Stop the current exercise timer first", self.page.locator("#notice").inner_text())
        self.assertEqual(self.page.locator(".timer-button").nth(1).inner_text(), "Start")
        self.page.select_option("#cycle-select", "2")
        self.assertEqual(self.page.locator("#cycle-select").input_value(), "1")
        self.page.locator("#save-exercises").click()
        self.assertIn("Stop the exercise timer before saving", self.page.locator("#notice").inner_text())
        self.assertEqual(self.saved_data(), self.data)
        self.page.locator(".timer-button").first.click()

    def test_export_names_include_scored_range_and_keep_all_data(self):
        self.data["activeSetId"] = "recorded"
        selected = self.data["sets"][1]
        selected["last"] = 8
        exercise = selected["exercises"][0]
        selected["exercises"] = [
            {**exercise, "position": position} for position in range(1, 9)
        ] + selected["exercises"][1:]
        write_json(Handler.data_path, self.data)
        self.page.clock.install(time="2026-12-06T12:00:00Z")
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.select_option("#cycle-select", "1")
        with self.page.expect_download() as backup_event:
            self.page.locator("#backup-button").click()
        backup = backup_event.value
        self.assertEqual(backup.suggested_filename, "mollychess-backup-061226-E00010008-C1.json")
        with open(backup.path(), encoding="utf-8") as file:
            self.assertEqual(json.load(file), self.data)

    def test_export_names_show_exact_sparse_ranges_and_selected_cycle(self):
        selected = self.data["sets"][0]
        exercise = selected["exercises"][1]
        positions = [1, 3, 222, 223, 984, 985, 1129]
        selected["last"] = 1129
        selected["exercises"] = selected["exercises"][:1] + [
            {**exercise, "position": position, "score": 0} for position in positions
        ] + selected["exercises"][2:]
        write_json(Handler.data_path, self.data)
        self.page.clock.install(time="2026-12-06T12:00:00Z")
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.select_option("#cycle-select", "2")
        with self.page.expect_download() as event:
            self.page.locator("#backup-button").click()
        self.assertEqual(
            event.value.suggested_filename,
            "mollychess-backup-061226-E00010001-E00030003-E02220222-I02230223-I09840984-A09850985-X11291129-C2.json",
        )

    def test_export_names_handle_empty_and_long_range_lists(self):
        self.page.clock.install(time="2026-12-06T12:00:00Z")
        with self.page.expect_download() as event:
            self.page.locator("#backup-button").click()
        self.assertEqual(event.value.suggested_filename, "mollychess-backup-061226-no-scored-C1.json")

        selected = self.data["sets"][0]
        exercise = selected["exercises"][0]
        selected["last"] = 99
        selected["exercises"] = [
            {**exercise, "position": position, "score": 0} for position in range(1, 100, 2)
        ] + selected["exercises"][1:]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.page.select_option("#cycle-select", "1")
        with self.page.expect_download() as event:
            self.page.locator("#backup-button").click()
        name = event.value.suggested_filename
        self.assertTrue(name.endswith("-more-C1.json"))
        self.assertLess(len(name), 220)

    def test_startup_finds_first_unscored_group_without_changing_records(self):
        selected = self.data["sets"][0]
        selected["first"], selected["last"] = 400, 416
        selected["exercises"] = [
            {"cycle": cycle, "position": position, "date": "", "seconds": None,
             "score": 0 if cycle == 1 and position < 410 else None,
             "maximum": None, "note": ""}
            for cycle in range(1, 8) for position in range(400, 417)
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.assertEqual(self.page.locator("#cycle-select").input_value(), "1")
        self.assertEqual(self.page.locator("#group-label").inner_text(), "Group 2 of 3")
        self.assertEqual(self.page.locator("#exercise-rows tr").first.get_attribute("data-position"), "408")
        self.assertEqual(self.saved_data(), self.data)
        self.page.locator("#prev-group").click()
        self.assertEqual(self.page.locator("#group-label").inner_text(), "Group 1 of 3")

    def test_jump_between_groups_preserves_unsaved_changes(self):
        selected = self.data["sets"][0]
        selected["first"], selected["last"] = 400, 416
        selected["exercises"] = [
            {"cycle": cycle, "position": position, "date": "", "seconds": None,
             "score": None, "maximum": None, "note": ""}
            for cycle in range(1, 8) for position in range(400, 417)
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        group = self.page.locator("#group-select")
        self.assertIn("Group 3 of 3 · #416–416", group.locator('option[value="2"]').inner_text())
        group.select_option("2")
        self.assertEqual(self.page.locator("#exercise-rows tr").first.get_attribute("data-position"), "416")
        self.page.locator('[aria-label="Exercise 416 result"]').select_option("1")
        self.page.once("dialog", lambda dialog: dialog.dismiss())
        group.select_option("0")
        self.assertEqual(group.input_value(), "2")
        self.assertEqual(self.page.locator('[aria-label="Exercise 416 result"]').input_value(), "1")
        self.page.once("dialog", lambda dialog: dialog.accept())
        group.select_option("0")
        self.assertEqual(self.page.locator("#exercise-rows tr").first.get_attribute("data-position"), "400")
        self.assertTrue(self.page.locator("#prev-group").is_disabled())
        self.page.set_viewport_size({"width": 390, "height": 844})
        navigation = self.page.locator(".group-nav").bounding_box()
        card = self.page.locator(".exercise-card").bounding_box()
        self.assertLessEqual(navigation["x"] + navigation["width"], card["x"] + card["width"])
        self.assertLessEqual(self.page.evaluate("document.documentElement.scrollWidth"),
                             self.page.evaluate("document.documentElement.clientWidth"))
        self.page.locator("#next-group").click()
        self.assertEqual(group.input_value(), "1")
        self.page.locator(".timer-button").first.click()
        group.select_option("2")
        self.assertEqual(group.input_value(), "1")
        self.assertIn("Stop the exercise timer", self.page.locator("#notice").inner_text())
        self.page.locator(".timer-button").first.click()

    def test_startup_moves_to_next_incomplete_cycle_and_handles_all_complete(self):
        selected = self.data["sets"][0]
        selected["last"] = 9
        selected["exercises"] = [
            {"cycle": cycle, "position": position, "date": "", "seconds": None,
             "score": 0 if cycle == 1 or (cycle == 2 and position <= 8) else None,
             "maximum": None, "note": ""}
            for cycle in range(1, 8) for position in range(1, 10)
        ]
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.assertEqual(self.page.locator("#cycle-select").input_value(), "2")
        self.assertEqual(self.page.locator("#group-label").inner_text(), "Group 2 of 2")
        self.assertEqual(self.page.locator("#exercise-rows tr").first.get_attribute("data-position"), "9")
        self.assertEqual(self.saved_data(), self.data)

        for exercise in selected["exercises"]:
            exercise["score"] = 0
        write_json(Handler.data_path, self.data)
        self.page.reload()
        self.page.wait_for_selector("#set-select option", state="attached")
        self.assertEqual(self.page.locator("#cycle-select").input_value(), "7")
        self.assertEqual(self.page.locator("#group-label").inner_text(), "Group 2 of 2")
        self.assertEqual(self.saved_data(), self.data)


if __name__ == "__main__":
    unittest.main()
