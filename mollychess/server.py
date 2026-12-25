#!/usr/bin/env python3
"""Local server and XLSX exporter for MollyChess."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import chess
import chess.engine
import chess.pgn
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

ROOT = Path(__file__).resolve().parent
MAX_BODY = 20 * 1024 * 1024
ANALYSIS_DEPTH = 12
EXPLORER_DEPTH = 16
MAX_EXPLORER_DEPTH = 30
MIN_REVIEW_LOSS = 50
WINNING_ADVANTAGE = 300


def review_candidate(best_score, played_score):
    best_mate, played_mate = best_score.is_mate(), played_score.is_mate()
    if played_mate and played_score < chess.engine.Cp(0) and not (best_mate and best_score < chess.engine.Cp(0)):
        return 2, None, "allowed_mate"
    if best_mate and best_score > chess.engine.Cp(0) and not played_mate and played_score.score() < WINNING_ADVANTAGE:
        return 1, None, "missed_mate"
    if not best_mate and not played_mate:
        loss = max(0, best_score.score() - played_score.score())
        if loss >= MIN_REVIEW_LOSS:
            return 0, loss, "pawn_loss"
    return None


def has_unrecognised_pgn_text(pgn):
    text = re.sub(r"(?m)^\s*\[[^\n]*\]\s*$|^\s*%[^\n]*|;[^\n]*|\{[^}]*\}", " ", pgn)
    text = re.sub(r"\d+\.(?:\.\.)?|\.\.\.|e\.p\.", " ", text)
    text = chess.pgn.MOVETEXT_REGEX.sub(" ", text)
    return bool(re.sub(r"[\s+#]", "", text))


def check_game_pgn(pgn):
    if not isinstance(pgn, str) or not pgn.strip() or len(pgn) > 30000:
        raise ValueError("Paste one completed PGN game of at most 30,000 characters.")
    if re.match(r"^\s*(?:[prnbqkPRNBQK1-8]+/){7}[prnbqkPRNBQK1-8]+(?:\s|$)", pgn):
        raise ValueError("This is a FEN position, not a game. Copy the completed game's PGN, including its moves and result.")
    if has_unrecognised_pgn_text(pgn):
        raise ValueError("Enter one valid PGN game; unrecognised text was found.")
    stream = io.StringIO(pgn)
    game = chess.pgn.read_game(stream)
    if not game or game.errors or chess.pgn.read_game(stream):
        raise ValueError("Enter one valid PGN game.")
    if game.headers.get("Result") not in ("1-0", "0-1", "1/2-1/2"):
        raise ValueError("Only completed games with a PGN result can be analysed.")
    if game.headers.get("Variant", "Standard").lower() not in ("standard", "chess", "normal"):
        raise ValueError("Only standard chess games are supported.")
    if not game.board().is_valid():
        raise ValueError("The game's starting position is invalid.")
    moves = list(game.mainline_moves())
    if not moves or len(moves) > 300:
        raise ValueError("The game must contain between 1 and 300 half-moves.")
    return game, moves


def analyse_game(pgn, color, engine_path, depth=EXPLORER_DEPTH):
    if not isinstance(pgn, str) or not pgn.strip() or len(pgn) > 30000:
        raise ValueError("Paste one completed PGN game of at most 30,000 characters.")
    if color not in ("white", "black"):
        raise ValueError("Choose White or Black.")
    if type(depth) is not int or not 1 <= depth <= MAX_EXPLORER_DEPTH:
        raise ValueError(f"Analysis depth must be an integer from 1 to {MAX_EXPLORER_DEPTH}.")
    game, moves = check_game_pgn(pgn)
    if not engine_path:
        raise ValueError("Stockfish was not found. Install Stockfish and add it to PATH, or start the app with --engine PATH.")
    candidates = []
    player_moves = 0
    try:
        engine = chess.engine.SimpleEngine.popen_uci(engine_path, timeout=15)
    except OSError as exc:
        raise ValueError(f"Could not start the chess engine: {exc}") from exc
    with engine:
        engine_name = engine.id.get("name", "UCI engine")
        board = game.board()
        for move in moves:
            if board.turn == (color == "white"):
                player_moves += 1
                best = engine.analyse(board, chess.engine.Limit(depth=ANALYSIS_DEPTH))
                best_move = best["pv"][0]
                played = best if move == best_move else engine.analyse(
                    board, chess.engine.Limit(depth=ANALYSIS_DEPTH), root_moves=[move])
                if depth != ANALYSIS_DEPTH:
                    best = engine.analyse(board, chess.engine.Limit(depth=depth))
                    best_move = best["pv"][0]
                    played = best if move == best_move else engine.analyse(
                        board, chess.engine.Limit(depth=depth), root_moves=[move])
                best_score = best["score"].pov(board.turn)
                played_score = played["score"].pov(board.turn)
                candidate = review_candidate(best_score, played_score)
                if candidate:
                    priority, loss, reason = candidate
                    candidates.append((priority, loss or 0, {
                        "ply": board.ply() + 1, "fen": board.fen(),
                        "moveNumber": board.fullmove_number, "played": board.san(move),
                        "best": board.san(best_move), "line": board.variation_san(best["pv"]),
                        "bestEvaluation": str(best_score), "playedEvaluation": str(played_score),
                        "loss": loss, "selectionReason": reason,
                        "whyPlayed": "", "whyBetter": "", "takeaways": "",
                    }))
            board.push(move)
    if not player_moves:
        raise ValueError("The selected side has no moves in this game.")
    candidates.sort(key=lambda item: (-item[0], -item[1], item[2]["ply"]))
    return {
        "pgn": pgn, "color": color, "white": game.headers.get("White", "?"),
        "black": game.headers.get("Black", "?"), "result": game.headers["Result"],
        "engine": engine_name, "depth": depth, "scanDepth": ANALYSIS_DEPTH,
        "moves": [item[2] for item in candidates[:3]],
    }


def game_replay(pgn):
    game, moves = check_game_pgn(pgn)
    board = game.board()
    initial = board.fen()
    positions = []
    for move in moves:
        entry = {"ply": board.ply() + 1, "moveNumber": board.fullmove_number,
                 "color": "white" if board.turn else "black",
                 "before": board.fen(), "san": board.san(move)}
        board.push(move)
        positions.append({**entry, "fen": board.fen()})
    return {"initialFen": initial, "moves": positions}


def exploration_board(fen, moves):
    if not isinstance(fen, str) or len(fen) > 120:
        raise ValueError("Invalid chess position.")
    if not isinstance(moves, list) or len(moves) > 300:
        raise ValueError("The variation must contain at most 300 half-moves.")
    try:
        board = chess.Board(fen)
    except ValueError as exc:
        raise ValueError("Invalid chess position.") from exc
    if not board.is_valid():
        raise ValueError("Invalid chess position.")
    san = None
    for move in moves:
        if board.is_game_over():
            raise ValueError("The game has already ended.")
        if not isinstance(move, str):
            raise ValueError("Invalid move.")
        try:
            played = chess.Move.from_uci(move)
        except ValueError as exc:
            raise ValueError("Invalid move.") from exc
        if played not in board.legal_moves:
            raise ValueError("That move is not legal in this position.")
        san = board.san(played)
        board.push(played)
    return board, san


def exploration_position(fen, moves):
    board, san = exploration_board(fen, moves)
    outcome = board.outcome()
    return {
        "fen": board.fen(), "san": san,
        "turn": "White" if board.turn == chess.WHITE else "Black",
        "moves": [] if outcome else [item.uci() for item in board.legal_moves],
        "result": board.result() if outcome else None,
    }


def import_puzzle(text, pgn_position):
    if not isinstance(text, str) or not text.strip() or len(text) > 30000:
        raise ValueError("Paste a FEN or one PGN of at most 30,000 characters.")
    if pgn_position not in ("start", "end"):
        raise ValueError("Choose the starting or final PGN position.")
    text = text.strip()
    if not text.startswith("[") and "/" in text.split()[0]:
        try:
            board = chess.Board(text)
        except ValueError as exc:
            raise ValueError("Invalid FEN position.") from exc
    else:
        text = re.sub(r"(?m)^([ \t]*\[[^\r\n]*\])[ \t]+(?=(?:\*|1-0|0-1|1/2-1/2)[ \t]*\r?$)",
                      r"\1\n\n", text)
        if has_unrecognised_pgn_text(text):
            raise ValueError("Invalid PGN: unrecognised text was found.")
        stream = io.StringIO(text)
        try:
            game = chess.pgn.read_game(stream)
            if not game or game.errors or chess.pgn.read_game(stream):
                raise ValueError("Enter one valid PGN.")
            if game.headers.get("Variant", "Standard").lower() not in ("standard", "chess", "normal"):
                raise ValueError("Only standard chess positions are supported.")
            board = game.board()
            if not board.is_valid():
                raise ValueError("Invalid starting position in PGN.")
            if pgn_position == "end":
                for move in game.mainline_moves():
                    board.push(move)
        except (ValueError, IndexError) as exc:
            raise ValueError(f"Invalid PGN: {exc}") from exc
    if not board.is_valid():
        raise ValueError("Invalid chess position. Check the pieces and side to move.")
    return exploration_position(board.fen(), [])


def describe_move(board, move):
    if board.is_castling(move):
        return "Castle kingside" if chess.square_file(move.to_square) > chess.square_file(move.from_square) else "Castle queenside"
    piece = chess.piece_name(board.piece_type_at(move.from_square)).capitalize()
    action = "captures on" if board.is_capture(move) else "to"
    description = f"{piece} from {chess.square_name(move.from_square)} {action} {chess.square_name(move.to_square)}"
    if move.promotion:
        description += f", promoting to {chess.piece_name(move.promotion)}"
    return description


def game_continuation(pgn, ply, fen):
    if not isinstance(pgn, str) or not pgn.strip() or len(pgn) > 30000:
        raise ValueError("Invalid saved game.")
    if type(ply) is not int or ply < 1:
        raise ValueError("This saved review does not identify a game move.")
    game = chess.pgn.read_game(io.StringIO(pgn))
    if not game or game.errors:
        raise ValueError("Could not read the saved game.")
    board = game.board()
    moves = list(game.mainline_moves())
    for index, move in enumerate(moves):
        if board.ply() + 1 == ply:
            if board.fen() != fen:
                raise ValueError("The saved position does not match the game.")
            continuation = moves[index:]
            return {"moves": [item.uci() for item in continuation], "line": board.variation_san(continuation)}
        board.push(move)
    raise ValueError("The saved move was not found in the game.")


def score_details(score):
    mate = score.mate()
    return {
        "cp": score.score(), "mate": mate,
        "mateWinner": ("white" if score > chess.engine.Cp(0) else "black") if mate is not None else None,
    }


def stream_position(handler, fen, moves, engine_path, depth=EXPLORER_DEPTH, played=None):
    if type(depth) is not int or not 1 <= depth <= MAX_EXPLORER_DEPTH:
        raise ValueError(f"Explorer depth must be an integer from 1 to {MAX_EXPLORER_DEPTH}.")
    board, _ = exploration_board(fen, moves)
    if board.is_game_over():
        raise ValueError("The game has ended in this position.")
    played_move = None
    if played is not None:
        if not isinstance(played, str) or not played or len(played) > 20:
            raise ValueError("Invalid saved move for comparison.")
        try:
            played_move = board.parse_san(played)
        except ValueError as exc:
            raise ValueError("The saved move is not legal in this position.") from exc
        if played_move not in board.legal_moves:
            raise ValueError("The saved move is not legal in this position.")
    if not engine_path:
        raise ValueError("Stockfish was not found. Install Stockfish and add it to PATH, or start the app with --engine PATH.")
    try:
        engine = chess.engine.SimpleEngine.popen_uci(engine_path, timeout=15)
    except OSError as exc:
        raise ValueError(f"Could not start the chess engine: {exc}") from exc
    with engine:
        try:
            handler.send_response(200)
            handler.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("Connection", "close")
            handler.end_headers()
            handler.close_connection = True
            achieved = 0
            latest = {}
            with engine.analysis(board, chess.engine.Limit(depth=depth), multipv=min(3, board.legal_moves.count())) as analysis:
                for info in analysis:
                    if not info.get("pv") or "score" not in info or "depth" not in info or info.get("lowerbound") or info.get("upperbound"):
                        continue
                    achieved = max(achieved, info["depth"])
                    score = info["score"].white()
                    result = {
                        "index": info.get("multipv", 1), "depth": info["depth"],
                        "move": info["pv"][0].uci(), "line": board.variation_san(info["pv"]),
                        "description": describe_move(board, info["pv"][0]),
                        "moves": [move.uci() for move in info["pv"]],
                        **score_details(score),
                    }
                    latest[result["index"]] = result
                    handler.wfile.write((json.dumps(result) + "\n").encode("utf-8"))
                    handler.wfile.flush()
            if not achieved:
                raise chess.engine.EngineError("No analysis was returned.")
            if played_move is not None:
                top = latest.get(1)
                matched = next((item for item in latest.values()
                                if top and item["move"] == played_move.uci() and item["depth"] == top["depth"]), None)
                if matched:
                    played_score = {**matched, "type": "played"}
                    handler.wfile.write((json.dumps(played_score) + "\n").encode("utf-8"))
                    handler.wfile.flush()
                else:
                    handler.wfile.write((json.dumps({"type": "phase", "phase": "played"}) + "\n").encode("utf-8"))
                    handler.wfile.flush()
                    played_depth = 0
                    with engine.analysis(board, chess.engine.Limit(depth=depth), root_moves=[played_move]) as analysis:
                        for info in analysis:
                            if "score" not in info or "depth" not in info or info.get("lowerbound") or info.get("upperbound"):
                                continue
                            played_depth = max(played_depth, info["depth"])
                            result = {"type": "played", "depth": info["depth"], "move": played_move.uci(),
                                      **score_details(info["score"].white())}
                            if info.get("pv") and info["pv"][0] == played_move:
                                result["line"] = board.variation_san(info["pv"])
                                result["moves"] = [move.uci() for move in info["pv"]]
                            handler.wfile.write((json.dumps(result) + "\n").encode("utf-8"))
                            handler.wfile.flush()
                    if not played_depth:
                        raise chess.engine.EngineError("No evaluation was returned for your move.")
                handler.wfile.write((json.dumps({"type": "phase", "phase": "after"}) + "\n").encode("utf-8"))
                handler.wfile.flush()
                after = board.copy()
                after.push(played_move)
                if after.is_game_over():
                    outcome = after.outcome()
                    result = {"type": "after", "depth": top["depth"] if top else achieved,
                              "cp": 0, "mate": None, "mateWinner": None}
                    if outcome.winner is not None:
                        result.update(cp=None, mate=0, mateWinner="white" if outcome.winner else "black")
                    handler.wfile.write((json.dumps(result) + "\n").encode("utf-8"))
                    handler.wfile.flush()
                else:
                    after_depth = 0
                    with engine.analysis(after, chess.engine.Limit(depth=depth)) as analysis:
                        for info in analysis:
                            if "score" not in info or "depth" not in info or info.get("lowerbound") or info.get("upperbound"):
                                continue
                            after_depth = max(after_depth, info["depth"])
                            result = {"type": "after", "depth": info["depth"],
                                      **score_details(info["score"].white())}
                            handler.wfile.write((json.dumps(result) + "\n").encode("utf-8"))
                            handler.wfile.flush()
                    if not after_depth:
                        raise chess.engine.EngineError("No evaluation was returned for the position after your move.")
            handler.wfile.write((json.dumps({"complete": True, "depth": achieved}) + "\n").encode("utf-8"))
            handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except (chess.engine.EngineError, TimeoutError) as exc:
            try:
                handler.wfile.write((json.dumps({"error": f"Chess engine failed: {exc}"}) + "\n").encode("utf-8"))
                handler.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
        finally:
            try:
                engine.quit()
            except chess.engine.EngineTerminatedError:
                pass


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    if len(encoded) > MAX_BODY:
        raise ValueError("Data exceeds the local storage limit")
    fd, temp = tempfile.mkstemp(prefix=".tracker-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def read_data(path):
    if not path.exists():
        return None, "empty"
    contents = path.read_bytes()
    return json.loads(contents), hashlib.sha256(contents).hexdigest()


def export_workbook(data):
    if not isinstance(data, dict) or data.get("version") not in (1, 2):
        raise ValueError("Unsupported data format")
    if data["version"] == 1:
        sets = [{"id": "original", "name": "Original set",
                 "cycles": data.get("cycles", []), "exercises": data.get("exercises", [])}]
    else:
        sets = data.get("sets")
        if not isinstance(sets, list) or not sets:
            raise ValueError("No training sets to export")
    wb = Workbook()
    recorded = wb.active
    recorded.title = "Recorded exercises"
    exercise_headers = ["Cycle", "Set position", "Planned / actual date", "Solve time (seconds)",
                        "Score", "Maximum points", "Legacy note / motif", "Set ID", "Set name",
                        "Motifs (JSON array)"]
    recorded.append(exercise_headers)
    cycles = wb.create_sheet("Cycles")
    cycles.append(["Cycle", "Target days", "Start date", "Actual finish date", "Set ID", "Set name"])
    exercises = wb.create_sheet("Exercises")
    exercises.append(exercise_headers)
    for training_set in sets:
        legacy_motifs = {}
        for item in sorted(training_set["exercises"], key=lambda exercise: exercise.get("cycle", 0)):
            note = item.get("note")
            if isinstance(note, str) and note.strip() and item.get("position") not in legacy_motifs:
                legacy_motifs[item.get("position")] = [note.strip()]
        for cycle in training_set["cycles"]:
            cycles.append([cycle.get("cycle"), cycle.get("targetDays"), cycle.get("start"),
                           cycle.get("finish"), training_set["id"], training_set["name"]])
        for item in training_set["exercises"]:
            motifs = training_set.get("motifs", {}).get(str(item.get("position")),
                                                        legacy_motifs.get(item.get("position"), []))
            row = [item.get("cycle"), item.get("position"), item.get("date"), item.get("seconds"),
                   item.get("score"), item.get("maximum"), item.get("note"),
                   training_set["id"], training_set["name"], json.dumps(motifs, ensure_ascii=False)]
            exercises.append(row)
            if any(item.get(key) is not None for key in ("seconds", "score", "maximum")) or item.get("note"):
                recorded.append(row)
    games = wb.create_sheet("Rapid games")
    games.append(["Username", "Game end date (UTC)", "Result", "Colour", "Archived game rating",
                  "Opponent rating", "Time control", "Rated", "Game URL", "Note"])
    ratings = wb.create_sheet("Rapid ratings")
    ratings.append(["Username", "Date", "Rating", "Phase", "Note"])
    for username, profile in data.get("profiles", {}).items():
        for game in profile.get("games", []):
            games.append([username, game.get("date"), game.get("result"), game.get("color"),
                          game.get("rating"), game.get("opponentRating"), game.get("control"),
                          game.get("rated"), game.get("url"), game.get("note")])
        for rating in profile.get("ratings", []):
            ratings.append([username, rating.get("date"), rating.get("rating"),
                            rating.get("phase"), rating.get("note")])
    for sheet in wb:
        # Text is always exported as text, even when it begins with "=".
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="17365D")
            cell.alignment = Alignment(wrap_text=True)
        for column in sheet.columns:
            letter = column[0].column_letter
            width = max(len(str(cell.value or "")) for cell in column)
            sheet.column_dimensions[letter].width = min(45, max(14, width + 2))
    result = io.BytesIO()
    wb.save(result)
    return result.getvalue()


class Handler(BaseHTTPRequestHandler):
    data_path = None
    engine_path = None

    def send_json(self, status, value):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def allowed_host(self):
        return self.headers.get("Host", "") in {
            f"localhost:{self.server.server_port}",
            f"127.0.0.1:{self.server.server_port}",
        }

    def do_GET(self):
        if not self.allowed_host():
            return self.send_json(400, {"error": "Invalid host"})
        path = urlsplit(self.path).path
        if path == "/api/data":
            try:
                with self.server.state_lock:
                    data, revision = read_data(self.data_path)
                return self.send_json(200, {"data": data, "revision": revision})
            except (OSError, ValueError) as exc:
                return self.send_json(500, {"error": f"Could not load saved data: {exc}"})
        files = {"/": ("index.html", "text/html; charset=utf-8"),
                 "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                 "/style.css": ("style.css", "text/css; charset=utf-8"),
                 "/molly-logo.webp": ("molly-logo.webp", "image/webp"),
                 "/favicon.ico": ("favicon.ico", "image/x-icon")}
        if path not in files:
            return self.send_json(404, {"error": "Not found"})
        filename, mime = files[path]
        body = (ROOT / filename).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "")
        if not self.allowed_host() or origin != f"http://{host}" or self.headers.get("X-Tracker-Request") != "1":
            return self.send_json(403, {"error": "Request must originate from the local app"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_BODY:
                raise ValueError("Invalid request size")
            body = json.loads(self.rfile.read(length))
            if self.path == "/api/data":
                if not isinstance(body, dict) or body.get("version") not in (1, 2):
                    raise ValueError("Unsupported data format")
                with self.server.state_lock:
                    _, current_revision = read_data(self.data_path)
                    if self.headers.get("X-Tracker-Revision") != current_revision:
                        return self.send_json(409, {"error": "Data changed in another tab. Reload before saving; copy any unsaved edits first."})
                    write_json(self.data_path, body)
                    _, revision = read_data(self.data_path)
                return self.send_json(200, {"ok": True, "revision": revision})
            if self.path == "/api/export-workbook":
                result = export_workbook(body)
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                self.send_header("Content-Disposition", 'attachment; filename="mollychess-export.xlsx"')
                self.send_header("Content-Length", str(len(result)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(result)
                return
            if self.path == "/api/analyse-game":
                if not isinstance(body, dict):
                    raise ValueError("Invalid analysis request.")
                result = analyse_game(body.get("pgn"), body.get("color"), self.engine_path,
                                      body.get("depth", EXPLORER_DEPTH))
                return self.send_json(200, result)
            if self.path == "/api/explore-position":
                if not isinstance(body, dict):
                    raise ValueError("Invalid position request.")
                return self.send_json(200, exploration_position(body.get("fen"), body.get("moves")))
            if self.path == "/api/import-puzzle":
                if not isinstance(body, dict):
                    raise ValueError("Invalid puzzle request.")
                return self.send_json(200, import_puzzle(body.get("text"), body.get("pgnPosition")))
            if self.path == "/api/game-continuation":
                if not isinstance(body, dict):
                    raise ValueError("Invalid game request.")
                return self.send_json(200, game_continuation(body.get("pgn"), body.get("ply"), body.get("fen")))
            if self.path == "/api/game-replay":
                if not isinstance(body, dict):
                    raise ValueError("Invalid game request.")
                return self.send_json(200, game_replay(body.get("pgn")))
            if self.path == "/api/stream-position":
                if not isinstance(body, dict):
                    raise ValueError("Invalid position request.")
                return stream_position(self, body.get("fen"), body.get("moves"), self.engine_path,
                                       body.get("depth", EXPLORER_DEPTH), body.get("played"))
            return self.send_json(404, {"error": "Not found"})
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            return self.send_json(400, {"error": str(exc)})
        except OSError as exc:
            return self.send_json(500, {"error": f"Storage error: {exc}"})
        except (chess.engine.EngineError, TimeoutError) as exc:
            return self.send_json(500, {"error": f"Chess engine failed: {exc}"})


def default_data_path(home):
    legacy = home / ".woodpecker-tracker" / "tracker.json"
    target = home / ".mollychess" / "tracker.json"
    if not legacy.exists() or target.exists():
        return target, False
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".migration-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            with legacy.open("rb") as source:
                shutil.copyfileobj(source, output)
            output.flush()
            os.fsync(output.fileno())
        try:
            os.link(temporary, target)
        except FileExistsError:
            return target, False
        return target, True
    finally:
        os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, help="Directory for records (default: ~/.mollychess)")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--engine", help="Path to a local Stockfish executable (default: stockfish on PATH)")
    args = parser.parse_args()
    try:
        if args.data_dir is None:
            data_path, migrated = default_data_path(Path.home())
            if migrated:
                print("Copied existing Woodpecker Tracker records to ~/.mollychess. The original remains in place; stop using the old app to avoid diverging records.", flush=True)
        else:
            data_path = args.data_dir.expanduser().resolve() / "tracker.json"
    except OSError as exc:
        print(f"Could not migrate existing records: {exc}", file=sys.stderr)
        return 1
    Handler.data_path = data_path
    Handler.engine_path = args.engine or shutil.which("stockfish")
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError as exc:
        print(f"Could not start server: {exc}", file=sys.stderr)
        return 1
    server.state_lock = threading.Lock()
    print(f"MollyChess: http://127.0.0.1:{server.server_port}/", flush=True)
    print(f"Local data: {data_path}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
