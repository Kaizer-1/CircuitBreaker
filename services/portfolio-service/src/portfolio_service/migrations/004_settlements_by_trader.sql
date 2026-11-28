-- Phase 8, the leaderboard (Q-11) ranks only traders who have traded: at least one settlement. The primary key is
-- (trade_id, trader_id), so "does this trader have a settlement?" would scan the whole table every 2 seconds; this
-- index answers it from the index alone.
CREATE INDEX IF NOT EXISTS settlements_by_trader ON settlements (trader_id);
