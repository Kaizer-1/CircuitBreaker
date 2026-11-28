# 0017 — Fail-Closed Release of Orphaned Reservations

- **Status:** Accepted — amends [ADR-0011](0011-synchronous-reservation-over-saga.md): replaces its supporting rule 3
  (orphan clean-up by a 120 s timer). The synchronous reservation, idempotency by `order_id`, the circuit breaker and the
  60 s publish limit all stay.
- **Date:** 2026-11-04
- **Deciders:** Kaizer Dewaswala (owner, Trading); for review by MD Asif Ali (portfolio-service) and Mohammad Oweis

## Context

ADR-0011 lets portfolio-service release any reservation that has seen no `OrderAccepted` within 120 s, and stops
order-service's outbox relay from publishing an `OrderPlaced` older than 60 s. It argues that because 60 s < 120 s, an
order can never reach the engine after its money was released.

While building Phase 2 we found that this only covers delays **inside order-service**. A wall-clock timer in
portfolio-service cannot know what the engine has decided or is about to decide:

| Case | What goes wrong with a 120 s timer |
|---|---|
| The engine is down or slow for more than 60 s while an `OrderPlaced` waits in `orders.v1` | Portfolio releases at 120 s; the engine comes back and matches the order on money that was handed back. |
| The engine appended `OrderAccepted` and a `TradeExecuted` to its store, then crashed before publishing them | Portfolio sees nothing, releases; on restart the engine publishes trades for released money. |
| portfolio-service's own consumer is behind | The `OrderAccepted` was published but not yet read; portfolio releases anyway. |

In each case a trade can settle against cash the trader may already have spent again, which breaks "no margin".

> **Fail-closed:** when a component is unsure, it chooses the *safe* outcome even if it is less convenient. Here the
> safe outcome is "keep the money reserved". The opposite, *fail-open*, would release it and hope.

## Decision

**Money is released only after the matching engine confirms it will never trade the order.** Nobody else decides.

1. **Sweeper (portfolio-service, policy P-15).** A reservation with no `OrderAccepted` after 120 s is not released. The
   sweeper asks order-service for an expiry: `POST /internal/v1/order-expiries` with `order_id`, `trader_id`, `ticker`
   (**A-19**). If order-service is down, the sweeper simply tries again on its next cycle (every 10 s). It records
   `expiry_requested_at` once order-service has accepted the request.
2. **Request (order-service).** order-service writes an `OrderExpiryRequested` into its outbox, exactly like a cancel
   request, and the relay publishes it to `orders.v1` with key = ticker. It does this even if it has no record of the
   order (it may have crashed before storing it). The `event_id` is derived from the `order_id` (UUIDv5), so repeated
   requests are one command to the engine.
3. **Answer (matching-engine, policy P-14),** as normal events in the event store and on `matching.v1`:

   | The engine's state for that order ID | Answer |
   |---|---|
   | Resting in the book | `OrderCancelled`, reason `ORDER_EXPIRED` (the rest of the order) |
   | Never seen | `OrderExpired`: a **tombstone**. The ID is remembered as dead and any later `OrderPlaced` with it is refused (no events) |
   | Already finished (filled, cancelled or expired) | Nothing: its earlier events already settled or released the money |

4. **Release (portfolio-service, policy P-06)** happens only on engine events: an order's remaining quantity reaching 0
   in a `TradeExecuted`, `OrderCancelled` (any reason) or `OrderExpired`. If the engine is down, the money stays
   reserved until it is back.

```mermaid
sequenceDiagram
    autonumber
    participant PS as portfolio-service
    participant OS as order-service
    participant RP as Redpanda
    participant ME as matching-engine
    Note over PS: Reservation for order 6c7d... has no OrderAccepted after 120 s
    PS->>OS: POST /internal/v1/order-expiries (A-19)
    OS-->>PS: 202 (written to the outbox)
    OS->>RP: OrderExpiryRequested to orders.v1 (key = ticker)
    RP->>ME: after any OrderPlaced already in that partition
    alt never saw the order
        ME->>RP: OrderExpired (tombstone) to matching.v1
    else order is resting
        ME->>RP: OrderCancelled reason ORDER_EXPIRED
    end
    RP->>PS: the answer, after any earlier events for that ticker
    PS->>PS: release the reservation (only now)
```

### Why the order of messages makes this safe

- `OrderPlaced` and `OrderExpiryRequested` for an order use the same key (its ticker), so they are in the **same
  `orders.v1` partition**, which the engine reads strictly in order. If an `OrderPlaced` was appended before the expiry
  request, the engine handles it first; the expiry then finds the order resting (cancel) or finished (nothing to do).
- If an `OrderPlaced` is appended **after** the expiry request (a relay that hung past 60 s, or a retried send), the
  engine has already written the tombstone and refuses it.
- All the engine's answers go to the same `matching.v1` partition in `sequence` order, so portfolio-service reads an
  order's `OrderAccepted` and trades before the answer to its expiry.
- This needs two things to stay true, both recorded in the [event catalog](../03-architecture/03-event-catalog.md):
  every producer uses the default key partitioner, and topics never change their partition count.

So no timing assumption is left: crashes and delays of any length can only make the release **later**, never unsafe.

### What happens in each failure

| Failure | Result |
|---|---|
| order-service crashes after reserving, before storing the order | No order exists; at 120 s the sweeper asks for an expiry; the engine never saw it → `OrderExpired` → released. |
| order-service crashes after storing, before publishing; back within 60 s | The relay publishes `OrderPlaced` as normal. |
| … back after 60 s | The relay marks the order `REJECTED` (`PUBLISH_TIMEOUT`) and never publishes it; expiry → `OrderExpired` → released. |
| The engine is down for minutes | `OrderPlaced` and then the expiry request wait in order. The engine returns, accepts (and may trade) the order while the money is still reserved, then cancels the rest (`ORDER_EXPIRED`) → leftover released. |
| The engine crashed between storing and publishing | On restart it publishes the stored events, then answers the expiry, in order. |
| portfolio-service is behind on `matching.v1` | Its sweeper skips that partition until it has caught up (see below), so it does not expire an order whose `OrderAccepted` is merely unread. |
| order-service is down at 120 s | A-19 fails; the sweeper retries on its next cycle. |
| A publish that hung (Redpanda down) | order-service stops waiting after a short attempt. Since Phase 3 the Kafka client also gives up on the message **10 s** after it was handed over and never sends it, and the relay starts no `OrderPlaced` send once the order is older than 50 s, so nothing the client holds reaches the broker after 60 s (see the note below). The expiry then finds an order the engine never saw → `OrderExpired`. |
| Redpanda unreachable from order-service for a long time (minutes, hours, a laptop asleep) | Every cancel and expiry request waits in the outbox and is published when Redpanda returns, however long that took (note below). The sweeper asks again every 5 minutes while the engine has not answered; the money stays reserved until it does. |
| A request that was already on the wire when the broker froze (paused, or a network split, rather than stopped) | No client can take it back: the broker may still append it when it resumes, at any time. If it lands before the expiry request the engine accepts it while the money is still reserved, then cancels it (`ORDER_EXPIRED`); if after, the tombstone refuses it. This is why the 60 s rule alone can never protect the money, and why fail-closed stays. |

**Note: making the 60 s rule true (Phase 3).** In Phase 2, `make test-e2e` showed a send that hung while Redpanda was
stopped being delivered when Redpanda returned, more than 60 s after the order was placed (accepted, then cancelled
`ORDER_EXPIRED`; the money was safe). The cause is the Kafka client library: an *idempotent* aiokafka producer never
gives up on a message, because dropping one would leave a gap in the sequence numbers the broker uses to detect
duplicates. order-service's producer is therefore **not idempotent**, with a **delivery timeout of 10 s** (aiokafka's
request timeout is a third of it, because the client re-checks a message's age only after a failed send, and the last
send can still wait for a reply and a metadata refresh). Two things make this safe: the engine drops a duplicate send by
`event_id` (`processed_commands`), and aiokafka keeps one request in flight per partition, so `orders.v1` stays in order.
The relay starts no `OrderPlaced` send after 60 s − 10 s = 50 s, and still rejects the order at 60 s. Integration tests on
a real Redpanda (stopped, then started again) prove both halves: an idempotent producer delivers the abandoned message
late, the bounded one never does, and a send fails within its 10 s while the broker is down. Fail-closed stays as
**defense in depth**: it covers what no client-side timeout can, a request that is already in the network when the
broker freezes.

**Note: no time limit for cancels and expiries (Phase 4).** During Phase 4 three market-maker bids on `ASTRYX` could
never be cancelled: A-07 answered `409` "cancel already pending" for ever, and their cash stayed reserved. The cause was
the outbox relay: it read only the last **15 minutes** of the outbox (one partition per minute), so a cancel still
unpublished after a longer outage (here the laptop slept) was never sent again. A rejected *order* was fine (the 60 s
rule rejects it), but a cancel or an expiry request must reach the engine however late, because until the engine
answers, the trader's money stays reserved. That broke the money guarantee this ADR exists for. Three changes, each
proven by a test:

1. **The relay finds a row of any age.** The outbox keeps its minute partitions (reading them stays cheap, and the
   relay never reads the tombstones of rows published long ago), but the relay now starts at a saved **cursor**
   (table `outbox_cursor`): the oldest minute that may still hold a row. It moves the cursor only past minutes it has
   read and found empty, and only once they are settled (older than 2 minutes: rows are always written at "now", so a
   settled empty minute stays empty). A row waiting for 25 minutes or 2 days is read on every pass until it is sent.
   A single "pending requests" partition would also be found at any age, but every published row would leave a
   tombstone in it that each pass must read: the classic Cassandra queue anti-pattern.
2. **A retry re-sends.** A-07 on an order whose cancel is pending, and A-19 asked again, put the **same** stored request
   back in the outbox (same `event_id`) and try to publish it at once; A-07 answers `202` as the first time (no longer
   `409`). The engine drops a second copy by `event_id` (`processed_commands`), so a request is acted on once.
3. **The sweeper asks again** every 5 minutes while the engine has not answered an expiry request, without limit. A
   request lost after it left order-service is sent again.

Tests: order-service's relay keeps a cancel and an expiry through 25 minutes of failed passes; a real Cassandra keeps
the cursor at a waiting row across a restart; a real Redpanda stopped for 25 (virtual) minutes receives both requests
after it returns (with the old 15-minute look-back put back, it receives neither); and the system model in
matching-engine's tests (the real engine) shows both orders closed and all money released after the outage, while the
old rule keeps it locked for ever.

**Sweeper scope.** Each portfolio-service replica only sweeps tickers whose `matching.v1` partition it currently
consumes, and only while that partition has no lag. This is not needed for safety (the engine's answer is), but it
avoids cancelling an order that was accepted and is still resting just because portfolio-service had not read the
`OrderAccepted` yet.

The 60 s publish limit in order-service stays. It is no longer what protects the money; it is what tells a trader
quickly (`REJECTED`, `PUBLISH_TIMEOUT`) that an order did not get through.

**Note: the outbox without tombstones (pre-chaos hardening, 2026-11-14).** Phase 5 measured the price of change 1
above: a published row was *deleted*, and Cassandra keeps a deleted row as a **tombstone** (a marker that hides the old
value until compaction may drop it). Every relay pass re-read the last minutes' partitions, so under load one poll read
about 2,000 tombstones to find about one live row. The outbox now never deletes:

1. **Rows are marked, not deleted.** Publishing (or dropping) a row writes `done = true`, an ordinary write. Every row
   expires one hour after it was written (the table's TTL), and leveled compaction removes the expired rows; nothing
   the relay reads is a tombstone of its own making.
2. **The relay never reads an old row again.** Each pass reads the rows written since the newest one it has seen, the
   slice that has just become settled (older than the 2-minute clock margin, so a row written late is found, once),
   and the few rows it saw that are not done yet. The cursor of change 1 stays: the oldest minute that may still hold a
   waiting row, where a restarted replica starts.
3. **The TTL cannot lose a request.** A cancel or expiry request still waiting after 20 minutes is written again at
   "now" (the same event, so the engine still acts on it once) and its old row marked done: while the service runs, a
   waiting request never reaches the TTL. When the relay starts, it sends again the stored cancel of every open order
   that asked for one (from the open-orders table), which covers a service or laptop stopped for longer than the TTL.
   An expiry request lost that way is asked again by the sweeper (change 3).

The tests of change 1 still pass unchanged (25 minutes of failed passes; a real Redpanda stopped for 25 virtual minutes;
the cursor across a restart), with two more: a request waiting 20 minutes is written again before its row expires, and
after a restart an open order's lost cancel is sent again.

The 60-minute soak that measured this found two more faults, both fixed with a test. (a) Both order-service replicas
run a relay, so both carried a waiting request forward and its copies doubled every 20 minutes; copies of one event now
collapse to the newest row. (b) Older than this note: a cancel waited for its order's `published` flag, which stays
unset when a publish attempt times out although Kafka delivered; the engine accepted the order, so the flag never came
and the cancel was never sent. A cancel now waits only while its order is `PENDING` (once the engine has answered, its
`OrderPlaced` went out).

Measured on kind over 60 minutes each (40 requests/s of 1-share placements and cancels from the load accounts, plus
the 20 bots; Cassandra's own counters, `nodetool tablestats`; both runs on mains power, because a laptop on battery
slows its CPU and one such run was thrown away):

| | Before (old outbox, history scan) | After |
|---|---|---|
| Tombstones per outbox read, average | 2,143 at minute 5, 2,750 at minute 41 (max 3,973) | 1.0 throughout (max 1) |
| Live cells per outbox read | 1–3 | 71–75: the rows written since the previous pass, the relay's real work |
| `POST /v1/orders` p95, order-service, whole run | 324 ms | 281 ms |
| order-service CPU per request (all its work, relay included) | 12.7 ms | 12.0 ms |
| Q-07 `status=open` for `load-01` (p50 / p95) | 1,695 / 2,757 ms, 2 errors | 38 / 436 ms, 0 errors |
| Q-07 `status=open` for `bot-01` (p50 / p95) | 1,694 / 2,828 ms, 2 errors | 25 / 224 ms, 0 errors |

Placement latency changed little: the tombstones cost Cassandra CPU on every relay pass, but a placement was never
waiting for that read. The open-orders table's own tombstones (a closed order's row is deleted) stay bounded at about
the last 10 minutes of a trader's closed orders (about 1,000 per listing for a load account closing 2 orders a second,
a handful for a person), because the table is flushed every minute and its tombstones may be purged after 10.

**Note: a memory of one hour (pre-chaos hardening, 2026-11-14).** The consequence below, "the engine must remember
every order ID it has seen", was estimated at about 100 bytes per order. Measured, it is about 250 bytes in memory and
about 280 more while a snapshot is written (the set is sorted and turned into JSON). After about 600,000 orders of load
tests on kind, the engine passed its 256 MiB limit and was killed at every start-up, so it could not trade at all. A
Phase 7 traffic spike adds about 100,000 orders in five minutes. The engine now remembers finished orders for **one
hour of event time**:

1. **`forget_before`** is one hour before the latest event the book applied, and never moves back (a wall clock can be
   corrected backwards). Event time, not the wall clock, so a rebuild elsewhere (time travel) forgets exactly what the
   live engine forgot, and the state hash still matches. It is part of the snapshot and of the hash.
2. **An order that closed before `forget_before` is forgotten.** Each finished or expired order now carries
   `closed_at`, the time of the event that closed it.
3. **An `OrderPlaced` whose `placed_at` is before `forget_before` is refused**, with no events, like a tombstoned ID.
   This is what keeps the guarantee: a copy of a forgotten order was placed before that order closed (order-service
   stamps `placed_at` before it reserves; the engine accepts, fills or expires it later), so its `placed_at` is before
   `forget_before` too. Inside the hour, the order is still remembered and refused as known. The one assumption is that
   order-service's clock is not ahead of the engine's (an order filled at once closes milliseconds after `placed_at`);
   here every pod reads the same node's clock. A legitimate order is never refused this way: the relay never publishes
   an `OrderPlaced` older than 60 s.
4. **What forgetting changes, and why it is harmless.** A cancel for a forgotten order is rejected as `UNKNOWN_ORDER`
   instead of `ALREADY_FILLED`; order-service answers a finished order's cancel itself. An expiry request for a
   forgotten finished order produces an `OrderExpired`, which changes nothing: portfolio-service releases only an
   `ACTIVE` reservation and order-service rejects only a `PENDING` order. An exact redelivery of any command is still a
   duplicate, because `processed_commands` keeps every command ID on disk.

Tests: a property test plays placements that arrive late or twice, expiries that come before their placement, clock
steps across the hour's edge and backwards, and restarts from snapshots, and checks that a placement is accepted
exactly when the order is new and placed after `forget_before`, and that every restarted book makes the same decisions
and has the same hash; a four-hour simulated run keeps the memory flat after the first hour (7,200 finished orders);
a snapshot stored before this change (200,000 orders, none with `closed_at`) counts them as closed at its own moment,
so they are forgotten together an hour later. Snapshots stored before 2026-11-14 are read that way. Specs: matching-engine
1.3.0 (`closed_at`, `forget_before`, and the hash rule), market-data 1.1.2.

*Why one hour and not less (owner's decision, 2026-11-23).* A shorter memory would make snapshots smaller (about 160
bytes per remembered order), and the profiling PR weighed 15 minutes. It stays one hour: the memory must be longer than
the longest outage the system is proven to survive, and the outage tests (`tests/integration/test_outbox_outage.py`,
the unit and system-model scenarios) hold Redpanda down for 25 minutes and then deliver the queued cancels and expiries.
A 15-minute memory would be shorter than a tested scenario. The snapshots' size is bounded instead by keeping fewer of
them (policy P-03 retention, [event sourcing](../03-architecture/04-event-sourcing-and-cqrs.md#snapshots)).

## Alternatives considered

| Alternative | Why rejected |
|---|---|
| **Keep ADR-0011's timer and document the gap** | Leaves a real path to trading on released money; the brief requires that it can never happen. |
| **Engine refuses orders older than 90 s; sweeper waits until its consumer has no lag** | Narrows the gap but keeps a timing assumption: an engine that crashes after storing a decision and stays down for more than 30 s can still publish trades for money that was released. |
| **portfolio-service publishes the expiry request to `orders.v1` itself** | Two producers on one topic, so two owners of one contract. order-service already owns `orders.v1` and has the outbox that makes publishing reliable. |
| **portfolio-service asks the engine over HTTP** | The engine cannot answer safely: an `OrderPlaced` might still be waiting in its partition. Only a message *in the same partition* is ordered after it. |
| **Saga with compensations** (rejected in ADR-0011) | Still the bigger change; the expiry request is one extra command, not a new process. |

## Consequences

- ✅ No trade can execute against released money, whatever the timing, crashes or delays. A property test drives
  random crashes, delays and late publishes through a model of the three services and checks exactly this.
- ✅ The engine's answer is an event, so expiries are in the event store, the audit trail and time travel.
- ❌ **Fail-closed has a price:** while the engine is down, orphaned money stays reserved. That is the intended trade:
  money is briefly unavailable rather than possibly spent twice.
- ❌ portfolio-service and order-service now call each other: order-service → portfolio-service for reservations (on the
  request path) and portfolio-service → order-service for expiries (background sweeper only). No request ever waits in a
  cycle, but A-19 is one more internal contract between the two teams.
- ❌ Two more event types (`OrderExpiryRequested`, `OrderExpired`), one more cancel reason (`ORDER_EXPIRED`), one more
  internal endpoint and action ID (A-19, from J-36).
- ❌ The engine must remember the order IDs it has seen per ticker (also in snapshots), to tell "never seen" from
  "finished". Measured 2026-11-14: about 250 bytes per order, plus about 280 while a snapshot is written; since then it
  remembers one hour of them (note "A memory of one hour" above), with placements older than that refused.
- ❌ An order that was accepted but whose `OrderAccepted` took more than 120 s to reach portfolio-service is cancelled
  (`ORDER_EXPIRED`). The sweeper scope above makes this rare.
- ❌ Cancels and expiry requests have no time limit, so after a long outage the relay re-reads every minute partition
  that still holds a row on each pass until it is sent. That is the price of never giving up on money.

## Common questions

**Q: What was wrong with releasing orphaned reservations after 120 s?**
A: A timer only knows how long it has waited, not what the engine decided. If the engine was down, or crashed after
storing a trade but before publishing it, portfolio could release money that was about to be traded.

**Q: What does "fail-closed" mean here?**
A: When portfolio is not sure an order is dead, it keeps the money reserved. Money is released only when the matching
engine, the only component that knows, confirms that the order can never trade.

**Q: Why does the expiry request go through order-service and Redpanda instead of an HTTP call to the engine?**
A: Safety comes from ordering. The request must be in the same partition as the order's `OrderPlaced`, so the engine
handles it after any `OrderPlaced` that was already sent. An HTTP call would overtake messages still waiting in the
partition. And `orders.v1` has one producer, order-service, which already has an outbox.

**Q: What is a tombstone and why do you need one?**
A: A stored event saying "this order ID is dead". If a delayed copy of the `OrderPlaced` arrives after the expiry,
the engine sees the tombstone and refuses it, so the released money can never be used by that order.

**Q: Why can a cancel or an expiry request never have a time limit, when an order can?**
A: A rejected order costs the trader nothing: the 60 s rule says "it did not get through" and the money comes back
through the expiry. A cancel or an expiry that is dropped leaves an order resting, or money reserved, for ever. So
those two are retried until the engine answers (Phase 4 note).

**Q: What does this cost?**
A: If the engine is down, orphaned money stays locked until it returns. portfolio and order-service now call each other
(one direction only in the background), and there are two more events and one more internal endpoint.
