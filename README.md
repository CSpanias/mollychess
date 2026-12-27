# MollyChess

A local-first Python tool for recording repeated chess exercise cycles, exploring public Chess.com Rapid results, reviewing games with a local engine, and keeping a chess study journal. A spreadsheet is not required.

Designed for [The Woodpecker Method](https://www.newinchess.com/the-woodpecker-method) by Axel Smith and Hans Tikkanen. The book has 222 Easy (1–222), 762 Intermediate (223–984), and 144 Advanced (985–1,128) exercises. No book positions are included; add your own.

## Install and run

Requires Python 3.10+ and [uv](https://docs.astral.sh/uv/). In the project directory:

```sh
uv tool install .
mollychess
```

Open the address printed by the command. Keep the terminal running while using the app, and press Ctrl+C to stop it. To change the port or data location:

```sh
mollychess --port 8765 --data-dir YOUR_DATA_DIRECTORY
```

By default, records are stored in `~/.mollychess/tracker.json`, outside the repository. Stop the old app before launching MollyChess: on first launch, existing default records are copied from `~/.woodpecker-tracker/tracker.json` if the new file does not exist. The original remains as a backup; avoid using both apps afterward. If you used `--data-dir`, continue using the same directory explicitly. The server listens only on the local loopback interface. It is not designed to be exposed to the internet or shared by multiple users.

To update an installed version from the local checkout, run `uv tool install --force .`. If the executable is not on your path, follow uv's setup instructions or run it from uv's tool bin directory.

For Game Analysis, install [Stockfish](https://stockfishchess.org/download/) separately and put its executable on your PATH, or start the app with `mollychess --engine "PATH_TO_STOCKFISH"`. The engine runs locally.

For detailed instructions, see the [documentation](docs/index.md). To build the MkDocs site locally:

```sh
uv run --extra docs mkdocs build --strict
```

## Use

- A set is the exercises you repeat; a cycle is one pass through the set, normally up to seven cycles. The initial Easy set contains exercises 1–222. Cycle one starts tomorrow by default and has a 28-day target, with eight exercises per day and six on the final day. Use **Sets & cycles** to create additional sets or edit cycle plans. The set and cycle selectors apply across the tracker.
- For later cycles, save a start and target, then use **Plan exercise dates** to schedule unscored exercises. Editing a cycle's start date does not automatically reschedule exercise dates.
- For each attempted exercise, record its actual date, solve seconds, score, maximum available points, and optional motifs. Motifs are hidden until revealed and shared across cycles. Open **Motif analysis** to compare scored attempts by motif and cycle, or **Session totals** for daily totals. **Start** begins a per-puzzle countdown with an adjustable limit, defaulting to two minutes. The timer stops when you make a board move or reach the limit; an alarm sounds at the limit. Keep the tracker tab open and audible. Save the group before navigating away.
- Use **Add** beside an exercise to paste a FEN or PGN from Chessvision, or **Edit** to replace or remove a saved position. Check the position and side to move, then use **Open** to practise in a pop-up with the timer. **Analyse position** stops the timer and shows local Stockfish suggestions for the current board. Play both sides, check the book's answer and record your own score. Positions are shared across the set's cycles and included in JSON backups.
- Use **Continue training** on Home to open the first unscored exercise in the selected cycle. In the puzzle, optionally save your own solution lines and mark checkmarked moves with `!`. The app suggests a score from the matching line, lets you correct it, and saves each exercise before opening the next. It cannot recognise solutions you have not entered.
- When every exercise in a cycle is scored and dated, the latest exercise date becomes its actual finish. You can override the finish manually.
- A score of zero counts as attempted. A cycle's points percentage is hidden until every scored exercise has a maximum. Session time is the sum of individual solve times and excludes review, research, and breaks.
- Connect your Chess.com username once. The app downloads public completed standard Rapid games and refreshes automatically before cycle one, after each cycle and 30 days after cycle seven. Missed refreshes run when you next open the app. Data is separated by username and retained locally.
- Comparison uses all cached games before the selected cycle, during its actual dates, and after its actual finish. Before and after can include other cycles. The app warns when complete history has not been refreshed through today. Game counts, ratings, and results can vary for reasons other than training.
- In **Game Analysis**, use **Games** to open saved reviews, refresh recent completed standard games from a Chess.com or Lichess username, or paste a PGN manually. The local engine assesses every move by both players and selects up to three of your positions for study. Older reviews can be upgraded with **Analyse all moves** without replacing their notes or links. Analysis can take several minutes.
- Link a game review to an opening using **Opening** in Game Analysis. **Opening match** shows the closest repertoire lines by exact move order. Choose a final move from the list or game board to save that portion separately under **From games**. Games with custom starting positions cannot be saved as opening lines. Deleting a line keeps the review linked to its opening; deleting an opening removes its links, not the reviews.
- Browse the whole game using the move list, navigation buttons or left and right arrow keys. Ratings are MollyChess engine estimates, not Chess.com classifications. Select pieces on the replay board to try a variation and use **Analyse position** for engine suggestions; **Return to game** restores the original position. Up to three selected study positions are marked; open one to reflect and explore it on an interactive board. Return to **Full game** without losing your review draft. Rechecks and exploration use depth 16 by default; change this under **Settings > Game Analysis**. Exploration does not alter the saved game or notes.
- In **Chess Journal**, save study notes, sources and practical cues. Link a note to a game-review position, record what you noticed, and revisit linked positions from the note.
- In **Openings**, use **Add opening** to create a repertoire for White or Black. Open a summary card to see its lines grouped by their first differing move, with lines from games kept separate. Add a line and play moves on the board, or use a line's **⋯** menu to study, practise, edit or delete it. Moves and optional notes for each move save automatically. Practice uses a focused board view and shows only moves already played; no spaced-repetition schedule is included.
- The **Export backup** button is at the top of the **Woodpecker Tracker** workspace. JSON backups include game reviews as well as training records.
- Export a JSON backup regularly. Restoring it replaces all current data; older single-set backups remain supported.

## Privacy and limitations

Training records are not sent to Chess.com or Lichess or stored in the repository. Local records are not encrypted; anyone with access to the data directory or local server may be able to read or change them. Automatic Rapid refreshes and manual recent-game refreshes contact the relevant platform's public API with the chosen username and download publicly available games. The Rapid dashboard includes rated and unrated games. Archive dates are UTC completion dates, and archive ratings are labelled as reported by Chess.com rather than assumed to be pre-game.

Two open tabs cannot silently overwrite one another: stale saves are rejected. Reload after a conflict, first copying any unsaved edits. Data is not synchronised between devices. The app provides no accounts or cloud hosting.

## Tests

```sh
python -m unittest discover -s tests
```
