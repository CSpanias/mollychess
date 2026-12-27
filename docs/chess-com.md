# Stats

## Connect public data

In **Woodpecker > Stats**, enter a Chess.com username and select **Connect username**. The app retrieves all available public completed standard Rapid game archives through the current UTC date, plus the current Rapid rating. A full history can involve many monthly archive requests. Select the information icon beside the username for refresh and privacy details.

The app refreshes the day before cycle one, when an actual cycle finish is saved, and 30 days after cycle seven's actual finish. A manual actual finish also counts. Each set has its own milestones; coinciding milestones use one refresh. If the app is closed, missed refreshes run the next time it opens. The browser tab must remain open during a refresh. Failed refreshes can be retried from **Stats** or by reopening the app. The current rating snapshot is from the actual refresh date, not retrospectively reconstructed for a missed milestone.

Games are stored locally by username. Refreshes merge games by URL so the same game is not counted twice. The username is sent to Chess.com; training records are not sent.

Rated and unrated games are included. Game dates are their UTC completion dates, not necessarily their start dates.

## Reading the dashboard

- **Rapid rating** is the current rating returned by the stats endpoint at the latest refresh.
- **W / D / L** counts cached wins, draws, and losses.
- **Game score** is `(wins + draws / 2) / games`, distinct from the percentage of games won.
- **Rating history** uses the player rating reported in each game archive. The app does not assume that this field represents the rating before a game.
- **Cycle comparison** uses the selected set and cycle. Before contains all cached games before its start; during contains games from its start through the actual finish, or through today while unfinished; after contains all cached games after its actual finish, through today. Earlier and later cycles can be included in the before and after periods.
- Each period shows game count, game score, W/D/L, average opponent rating when available, and first and last archived ratings when available. Archive ratings are as reported by Chess.com, not assumed pre-game ratings.

The comparison updates from saved games when you select a cycle or a refresh completes. Between milestones, cached results may not include the latest games.

Changes in rating or results do not prove that training caused them. Opponents, game volume, and many other factors can also affect results.
