# Training

Under **Settings > Interface**, choose Light, Dark or System. System follows your device's colour preference. The setting is saved with your app data and included in backups.

The weekly plan is currently hidden. Previously saved plans remain in your data and backups.

## Sets and cycles

[The Woodpecker Method](https://www.newinchess.com/the-woodpecker-method) by Axel Smith and Hans Tikkanen contains 222 Easy exercises (1–222), 762 Intermediate exercises (223–984), and 144 Advanced exercises (985–1,128). No book positions are included; add your own.

A **set** is the group of exercises you repeat. A **cycle** is one pass through that set, normally repeated for up to seven cycles. The set and cycle selectors apply throughout Woodpecker Tracker. The submenu beneath the main navigation provides **Training**, **Sets & Cycles**, **Motif Analysis** and **Stats**. The compact cycle summary shows progress, solve time, solved rate and planned finish above the exercise log. Hover over a value for its additional detail.

A new tracker starts with the Easy set. In **Sets & Cycles**, select **Easy** or **Custom range**, enter an optional name, start date, and target days, then select **Create set**. Custom endpoints are inclusive: for example, 400–700 contains 301 exercises. All seven cycles retain the book's exercise numbers. The new set is selected automatically; use the **Set** selector to return to any previous set. Existing records are not replaced.

To delete a set, select it using the **Set** selector, then open **Sets & Cycles**, choose **Delete selected set** and review the confirmation. The selector shows the first cycle's start date and scored count to help distinguish sets with the same name. Deleting permanently removes all of that set's cycles and exercise records, but leaves other sets and Chess.com data intact. Export a JSON backup first if you may need to restore it. At least one set must remain; stop any timer and save or discard edits before deleting.

The first cycle is scheduled across the chosen target days. The app divides the number of exercises by the target days, rounding up to a daily target, then schedules the remainder on the final scheduled day. For small sets or long targets, the schedule may end before the planned finish.

## Cycle setup

A new tracker contains seven cycles of 222 set positions. Cycle one defaults to a 28-day target, starting the day after the tracker is first opened. The first cycle is scheduled as eight exercises per day for 27 days, then six on the final day. Change the start or target to match your plan.

**Planned finish** updates as you enter the start and target, using the suggested target when no target is entered. It is a preview until you save the cycle. **Actual finish** is filled automatically with the latest exercise date once all exercises in that cycle are scored and dated. A start date on or before that finish is required. You can enter or override the actual finish manually; a manually entered date is preserved. If a score is removed, an automatically filled finish is cleared until the cycle is complete again.

For later cycles, a suggested target is half the previous cycle's actual elapsed days, rounded up. Set the next start date after your chosen break. Once the cycle details are saved, use **Plan exercise dates** to distribute unscored exercises over the target days.

!!! warning
    Changing a cycle's start or target does not automatically reschedule exercises. Use **Plan exercise dates** to replace dates on unscored exercises, or edit individual dates. Scored exercises retain their dates.

## Record an exercise

When you open or reload the app, it selects the first cycle with an unscored exercise in the active set and shows the group containing that exercise. A score of zero counts as scored. If every cycle is scored, it shows the last group of the last cycle. You can still select any cycle or group manually; the app does not change your records or start dates when choosing where to open. The summary beside the set and cycle selectors shows progress for the selected cycle.

Select **Add** in an exercise's Position column to open a compact window, then paste a FEN or PGN, such as the text shown by Chessvision's browser extension. For a PGN, choose either its starting position (the default, including a FEN setup header if present) or its final main-line position. Select **Save position**, then verify the board and side to move in the puzzle window: the scanner may not know whose turn it is. Close the puzzle when finished. To replace or remove a saved position, select **Edit** beside **Open** and use **Replace or remove position**.

Select **Open** to practise in the puzzle window. Start the timer, calculate your answer, then select a piece and destination: a legal move stops the timer automatically. Selecting a piece or an invalid destination does not stop it. Play moves for both sides and use **Back**, **Reset board** or **Flip board** as needed. The app checks whether moves are legal, but does not play an opponent. If you have not entered solution lines, compare your answer with the book and record your own score. The PGN's moves are not saved as a solution.

### Focused sessions and solution lines

Choose **Continue training** on Home to open the first unscored exercise in the selected cycle. Play the moves for both sides and choose your result. **Save** records the actual date and solve time while keeping the current puzzle open; **Save and next** records them and opens the next unscored exercise. Close the puzzle to pause; returning to Continue training finds the next unscored exercise. The exercise log remains available for manual entry.

Each exercise is simply **Solved** or **Not solved**. Count it as solved only if, within the time limit, you saw the first move, the point behind it and the best defence.

Select **Edit** beside a puzzle and use **Manage saved solution lines**. Optionally enter each complete variation on its own row in standard chess notation, starting at the saved puzzle position. For example:

```text
1. e4 e5 2. Nf3
1. e4 c5 2. Nf3
```

The app suggests **Not solved** if your first move is not in an entered line, and **Solved** if you play an entered line to the end. Change the result before saving if it does not reflect what you saw. Only your entered lines are checked; a mismatch is not proof that a move is wrong. **Check Solution** stops the timer, displays your entries and, if you have played moves, shows **Correct ✓** when they complete an entered line or **Wrong ✗** otherwise. Only the first check of each attempt is judged. Revealing or using engine analysis stops the automatic suggestion for that attempt. Positions and solution lines are shared across cycles; replacing a position with a different one removes its saved lines, without changing historical results. Saved PGN moves are not imported as a solution automatically. A position alone does not reliably record the move number, so played moves are numbered from the first number in your saved solution (for example `30... Rxh2`). Without one, the position's own number is used.

Select **Analyse position** in the pop-up to stop the timer and request up to three Stockfish suggestions for the current board. Select a suggestion or a move in its **Full line** to play through it; analysis follows the board as you explore. **Reset board** returns to the saved starting position. Evaluations are from the starting side's perspective, even if you flip the board. Select **Hide analysis**, or restart the timer, to hide suggestions and stop the engine. Analysis requires a local Stockfish installation and uses the depth from **Settings > Game Analysis**. It does not change the saved position or score.

Positions belong to the exercise in that set, so they are available in all seven cycles. Replacing or removing a position affects every cycle but keeps the exercise records. They are saved locally and included in JSON backups. Moves played on the board are temporary.

1. Choose the set and cycle, then use the group selector or arrows to navigate groups of eight.
2. Enter the actual date on which the exercise was attempted.
3. Enter solve time in seconds, or choose a **Puzzle limit (minutes)** and use **Start** and **Stop** for that row. The limit defaults to five minutes each time you open or reload the page.
4. Choose **Solved** or **Not solved** in the **Result** column.
5. After solving, open **Select motifs** in the **Motif** column and choose any applicable motifs. Motifs save automatically, separately from exercise results and times, and are hidden by default so they do not reveal the theme before you solve it. Select a motif again to remove it. Enter a custom motif and select **Add motif** if it is not listed. If saving fails, use **Retry saving motifs** or **Save exercises**.

Motifs belong to a puzzle within a set and are shared across its cycles. M1 through M5 mean mate in one through five. Existing note text is preserved per cycle. For puzzles without an explicitly saved motif selection, the earliest non-empty cycle note is treated as one legacy motif, without splitting or changing the text. Show the motifs to review and replace it with standard selections if appropriate; clearing the selection prevents the legacy text from reappearing as a motif.

Open **Motif Analysis** when you want to review the selected set. It groups attempts by motif and cycle, showing how many were solved and the solved rate. Search motifs, filter by cycle, and sort by name, solved rate or attempts. An attempt with multiple motifs counts towards each motif, so rows overlap. A puzzle without a result does not count as an attempt. Small samples and repeated puzzles may not represent general strengths or weaknesses. Analysis uses saved data and is hidden until opened.

**Start** begins a countdown for that puzzle, either from the exercise log or from its puzzle window. Only one timer can run at a time. Making a legal move stops it; you can also stop it manually when you settle on an answer or give up, before consulting the solution. At the limit, an alarm sounds, the timer stops automatically, records the limit in solve seconds, and displays a time-up message. It does not enter or change your result or save automatically; check the solution, choose your result, and select **Save exercises**.

Restarting a stopped timer includes any seconds already entered for that puzzle, rather than granting another full allowance. Clear solve seconds for a fresh attempt or increase the limit if the recorded time has already reached it. The limit and active solve-seconds field cannot be edited while timing. Manually entered times and historical records are not capped.

Research, solution review, and breaks are excluded. Session time is the sum of the exercise solve times recorded for that date.

The alarm is scheduled when you select **Start**, so you can switch to another browser tab while solving. Keep the tracker tab open and audible, and prevent your computer from sleeping; muted tabs, sound settings, browser restrictions, or sleep can prevent or delay the alarm. Browsers may also delay the visual update in a background tab. Stop the timer before leaving the training group, closing the page, or saving. Unsaved changes and an active timer are not included in exports.

## Results and totals

**Not solved** counts as an attempted exercise; leave the result blank (–) for unattempted ones. The cycle summary shows the percentage of attempted exercises you solved. Results recorded earlier with points show as **Solved** only when they had full marks; the old points stay in your data file unless you change that result.

## Game Analysis

Install [Stockfish](https://stockfishchess.org/download/) separately and add its executable to PATH, or start the tracker with `--engine PATH_TO_STOCKFISH`. In **Game Analysis**, open **Games**, select Chess.com or Lichess, enter your username and choose **Refresh games**. The app loads up to 20 recent completed standard games, then **Analyse** runs the selected game locally from your colour's perspective. **Open review** returns to an existing review for the same game and colour. Games and reviews remain on this computer and are included in JSON backups; refreshing is manual. Your username is sent to the selected platform. The Lichess request examines the latest 50 games, so fewer than 20 may be shown if many are unsupported. Chess.com data can be delayed by its API cache.

Alternatively, open **Paste a PGN instead**, paste one completed standard-chess PGN and select your colour. Copy the full PGN including the moves and result; a FEN describes only one position and cannot provide the game history. Only public games available from each platform's API are loaded. Unsupported variants, unfinished games and games without a usable PGN are skipped; manual PGN entry remains available.

The local engine initially analyses every move by both players at depth 12, then rechecks each at the configured analysis depth. The move list shows MollyChess estimates, not Chess.com classifications: the top engine move is **Best**, and other moves are rated by how much they reduce your estimated winning chances: less than 7 percentage points is **Good**, 7 to 12 **Inaccuracy**, 12 to 20 **Mistake**, and 20 or more **Blunder**. This means the same pawn loss counts for less when one side is already well ahead. From an equal position, an inaccuracy is a loss of about 0.8 pawns. Winning chances use [Lichess's published formula](https://lichess.org/page/accuracy). Mate scores are handled separately, not converted to pawn values. The selected move's scores are from the moving side's perspective. Scores and labels are estimates, not proof that a move was good or bad.

Up to three of your own positions are also selected for the review questions. A move must rate at least as an inaccuracy to qualify. Allowing a forced mate also qualifies; missing a forced mate qualifies only if your move no longer has at least a three-pawn advantage. A slower forced mate for the same side is not treated as an evaluation drop. Mate-related results are prioritised separately from pawn losses. Older reviews can use **Analyse all moves** to add assessments without replacing existing study positions, notes or links. **Reanalyse all moves** updates assessments but retains those existing study positions.

An opened review shows the whole game in a focused view. Select a move in the list or use the navigation controls or left and right arrow keys to replay it. With **Engine** on, numbered markers identify the selected study positions; choose one from **Study positions**, or select its move and choose **Study this position**. Games without selected positions can still be replayed. **Full game** returns to the replay without discarding your draft notes. Use **Games** to choose another review; save any notes first.

On the replay board, select a piece and destination to try moves from the current position. **Engine** is off by default, hiding move ratings, explanations, suggestions and study positions so you can analyse the game yourself first. Turn it on to see them and to analyse the current board as you replay or try moves. **Back in variation** undoes a trial move, and **Return to game** restores the selected game position. Selecting another game move also returns to the original game; trial moves never change the saved PGN.

Each assessed move has a short explanation: a forced mate, or material won or lost within about five moves. Otherwise it says roughly how many pawns the move cost, what the opponent's best reply is (and what it attacks), and, where the board shows it, what the better move would have done, such as developing a piece, castling, taking space in the centre or attacking something. A move rated good is called fine and no alternative is shown. Engine lines are cut to five moves. These are simple observations, not a full account of the engine's reasoning, and tactics are not named. Reviews analysed earlier need **Reanalyse all moves** to gain explanations.

Choose **Save as puzzle** on either analysis board to snapshot its current position. If you are trying a variation, the puzzle starts where the variation began and your moves are filled in as the solution. Name the puzzle, optionally choose or type categories and select **Add category** for each, and enter one or more solution lines in chess notation, with both sides' moves and one alternative per line. The app checks that the moves are legal before saving. Find your puzzles under **Tactics > Custom Puzzles**. Categories are visible when editing, but hidden in the list and practice view. **Practice** opens a puzzle window. Play your moves without a timer; matching opponent replies play automatically. Use **Check line** to check your attempt or **Check solution** to reveal the saved lines. **Next puzzle** continues through the list in its order when practice began. Wrong lines and solutions revealed before solving are marked **Needs practice** and appear first in the list. The mark clears when you reopen the puzzle and solve it without a wrong check or revealing the solution. Edit or delete puzzles from the list. These puzzles, categories, solutions and practice marks are included in backups but do not change Woodpecker sets, scores or cycles.

Use **Link opening** to link a review to an opening and optionally a specific line. **Opening match** compares the complete game against repertoire lines by exact move order, without matching transpositions. It shows the longest matching line or lines, the last matching move, and whether the game differs, the line ends, or the game ends there. Lines saved from games are kept separate and do not replace repertoire matches. To save any portion of the game, choose a final move from **Save game through** or select it in the move list, then choose **Save game line**. Name the line to save it under **From games** within the opening; existing repertoire lines remain unchanged. Exact duplicates are not saved again. Games with custom starting positions cannot be saved as opening lines.

Use **Previous position** and **Next position** to review one position at a time. The board's rank and file labels follow your chosen colour. The actual game continuation is shown in notation beside the board. Select a piece and destination to try moves, or use **See what happened** followed by **Next move** to replay the original game. Select **Reveal suggestions** when you are ready to see Stockfish's choices. The played move's Stockfish continuation can be expanded and followed, when available. Select a line to highlight its next move, then use **Next move** to follow it. In an expanded line, select a move to play through to that point; **Back** and **Reset board** let you try alternatives. The left and right arrow keys also step backwards and forwards through the selected line, except while editing notes or using form controls.

The explorer analyses up to three choices and stops at depth 16 by default. Change the analysis depth from 1 to 30 under **Settings > Game Analysis**; it controls both rechecking new games and exploration, not the initial depth-12 scan. Rechecking every move can substantially increase game analysis time. There is no universally best depth: higher settings can take substantially longer, especially with three lines. The activity bar indicates that analysis is running, not how long remains. Stop or restart the engine using its controls.

Explorer evaluations are estimates from your perspective in pawns, with descriptive labels for their approximate size. A positive value favours you. Forced mates use a separate score: for example, +M5 means mate for you in five moves, and -M5 means mate against you in five moves. These are not pawn values. At the original position, the explorer compares your played move with Stockfish's top choice and identifies it when it is among the top three. It also analyses the position after your move separately and shows the before-and-after evaluation and change. Each other suggestion is compared with the top choice at the current position; those comparisons are not before-and-after changes. Numeric differences are shown only for matching search depths. Mate scores are handled separately rather than converted to pawn differences. These extra evaluations can take time. Scores and suggestions can change with engine version, depth, and position. The selected line is a snapshot, so you can continue following it even if newer suggestions change.

Answer the review questions one at a time using **Previous question** and **Next question**. Notes stay in your draft while you move between questions and positions; select **Save review notes** to save them before leaving the review. Choose a saved review to return later. To remove one, select it and choose **Delete selected review**, then confirm; this permanently deletes its analysis and notes, including unsaved edits, but keeps other reviews and training data. Export a JSON backup first if needed. The PGN, engine name and depth, analysis, settings, and saved notes are included in JSON backups. Games and analysis stay local.

## Chess Journal

Open **Chess Journal** to browse your saved notes. Select a note to read it, choose **Linked games** to see related positions, or choose **Edit note** to make changes. Choose **New note** to write an idea in your own words. Give it a title and study notes, and optionally add a book or other source, chapter, HTTP or HTTPS source URL, and a practical cue for what to look for in a game. The source appears below the title. The writing fields expand to fit their text. Save changes before returning to the notebook or leaving the journal.

Study notes support Markdown, including headings, lists, tables, emphasis, links and code. For example, start a line with `- ` for a bullet or surround text with `**` for bold. Notes are saved as Markdown and rendered locally in the journal and linked game reviews. Raw HTML is shown as text and images are not loaded. Existing plain-text notes remain available.

In Game Analysis, select any position in a saved game's move list, then open **Link journal notes**, choose a note and save the link with an optional observation. The link refers to the displayed game position, not a variation you try. From a journal note, open **Linked games**, choose a saved game and select **Choose position** to start the same workflow. Analyse a recent or pasted game first if it is not yet saved.

The engine-selected study positions also have their own **Link journal notes** control. There you can choose **Applied**, **Missed opportunity**, or **Not sure**, add an observation, and select **Save review notes**. Linking is manual; the app does not decide whether you applied a concept. Open a linked position from the note's history to revisit it.

Deleting a journal note also deletes its links and observations in game reviews, but not the games. Deleting a review removes its links but keeps the journal notes. Journal entries and links are included in JSON backups.

## Openings

**Start review** at the top of Openings or on Home starts a queue across all openings, containing only playable lines due today or earlier, including new lines. **Next line** advances through that queue; lines scheduled for the future are excluded even if marked Needs practice. Your existing review schedule and save/retry behaviour still apply.

For custom puzzles, **Start review** on Home or in **Tactics > Custom Puzzles** queues only puzzles marked **Needs practice**. **Next puzzle** stays within that queue. In custom practice, the opponent replies after one second using the first saved line matching your moves so far. Back and reset do not trigger opponent replies. A wrong move without a matching continuation has no automatic reply; check the line or reset to try again.

Open **Openings**, name an opening and choose the colour you play. Each card shows its total lines and linked games. Open a card to see repertoire lines grouped by their first differing move; shorter and empty lines are shown separately when needed. Game-derived lines remain under **From games** and are grouped independently. Use the **Linked games** dropdown beside **Add line** at the top to open a linked game review.

Choose **Add line**, enter a line name and select **Start on board**, then play the moves for both sides. Each move is saved automatically. After a move, add an optional note in **Note for this move**; it saves automatically when you pause typing. Use **Back** and **Next move** to revisit moves and their notes. Playing a different move from an earlier position replaces the remaining moves and notes only after confirmation. You can also remove the current move and everything after it, with confirmation. Use **Edit** to continue an existing line.

Choose **Study** to step through the moves and see each move's note. Choose **Practice** to play your colour; the app plays the opponent's saved moves after a short pause. Use **Back** and **Next move**, or the left and right arrow keys, to navigate. Practice navigation only revisits moves already played; return to the latest position to continue. Navigation does not change your progress or review schedule. The move count and progress bar track only your moves, not the opponent's replies. Practice compares against the selected saved line, not all valid chess moves.

Each line with a move for your colour starts **Ready for review**. A correct attempt schedules its next review for one day later; each consecutive correct attempt adds one day to the interval. Any wrong move marks the line **Needs practice**, resets its interval and schedules it for tomorrow. Finish or restart the line to try again; a correct attempt after restarting clears the mark. Practising early also updates the schedule. Dates follow your device's local day. Editing a line's moves resets its review schedule; editing its name or notes does not. Review schedules, lines and notes are saved locally and included in backups.
