# Build order

Follow this from top to bottom. Make only the files in the current step. Run the check. Stop until the check passes, then start the next step.

`STRUCTURE.md` says what each file is for. This file says when to build it.

Work in the `protocol_monitor` folder. In VS Code open a terminal with **Terminal, New Terminal** and stay in that folder for every check.

## How to work

1. Build only what the step lists under **Make**.
2. Run the check under **Stop and check**. Every line must pass.
3. Run **all earlier tests** too, so a new step cannot silently break an old one:

```
python -m tests.test_formatter
python -m tests.test_monitor_core
python -m tests.test_protocol
python -m tests.test_components
python -m tests.test_frame_assembler
python -m tests.test_bench_core
python -m tests.test_serial_link
python -m tests.test_commands
python -m tests.test_component_log
python -m tests.test_series_store
python -m tests.test_navigator
python -m tests.test_bench_store
```

Run only the ones that exist so far. If `python -m` fails on the import path, run the file directly, for example `python tests/test_protocol.py`.

4. Commit when the step passes.

## Where the project stands

| Phase | What | State |
|---|---|---|
| **1** | Raw link monitor | **Done** (old steps 1 to 12) |
| **2** | Backend for the test bench, proven in a console | Next |
| **3** | Frontend: overview, component screen, analysis panel | After Phase 2 passes |
| **4** | README and report | Last |

Phase 1 files, all working: `config.py`, `models.py`, `formatter.py`, `monitor_core.py`, `port_watcher.py`, `serial_link.py`, `main.py`, `ui/theme.py`, `ui/app_window.py`, `ui/status_bar.py`, `ui/diagram_panel.py`, `ui/log_table.py`, `ui/controls.py`, `ui/counters.py`, and the tests `test_formatter`, `test_monitor_core`, `fake_source`.

The old steps 13 (edge cases), 14 (README) and 15 (report) are replaced by steps 2.15, 4.1 and 4.2 below.

## Two ideas that run through every step

- **Each component has controls and feedback** (`STRUCTURE.md` section 6). The user adjusts a control (for now the ESC/Motor's **throttle**) and the micro sends feedback (for now RPM). A component with no controls can still be received from, logged and saved.
- **Each component has its own CSV file**: `data/strobes.csv`, `data/gps.csv`, `data/esc_motor.csv`, `data/lidar.csv`.

---

# Phase 2: Backend

No new screen is built in this phase. Each step is checked from a test or from the console.

## Step 2.1 Settings, names, and the protocol placeholder

**Make:** additions to `config.py` and `models.py`, plus `protocol.py` and `tests/test_protocol.py`

- `config.py` gets the settings from section 13 of `STRUCTURE.md`: `FRAME_TIMEOUT_S`, `REPLY_TIMEOUT_S`, `ECHO_WINDOW_S`, `WRITE_TIMEOUT_S`, `SEND_QUEUE_MAX`, `PORT_RETRY_S`, `SERIES_MAX_POINTS`, `TEST_HISTORY_MAX`, `MESSAGE_HISTORY_MAX`, `BENCH_STATE_FILE`, `COMPONENT_DATA_FOLDER`, `COMPONENT_CSV_FLUSH_S`, `COMPONENT_CSV_BUFFER_MAX`.
- `models.py` gets `Component`, `LinkCode`, `InfoKind` (RPM, THROTTLE), `MessageKind`, `Message` and `TestRecord`. The text of `Direction.TO_CONVERTER` becomes "To micro". `Counters` gets separate "last to PC" and "last to micro" times.
- `protocol.py` is the **placeholder**: connection message of 3 bytes (header, package, checksum), data message of 5 bytes (header, information, value as 2 bytes big-endian, checksum). The checksum is the XOR of the bytes before it. Information bits: RPM on the first bit and **throttle on the third bit** (a placeholder, because the PDF defines no bit for it). The second bit (BERP) is left unused for now. You replace its inside later with your real byte structuring. The functions stay the same.

**Stop and check**

```
python -m tests.test_protocol
```

Pass, with the placeholder:

| Check | Expected |
|---|---|
| Decode `80 04 84` | Connection message. ESC/Motor is `01`. Strobes, GPS and Lidar are `00`. Checksum OK. |
| Decode `20 80 06 A4 02` | Data message. ESC/Motor, RPM, value 1700. Checksum OK. |
| Encode ESC/Motor, throttle, 40 | `20 20 00 28 28`, and it decodes back to the same message. |
| Change the last byte of any of these | Checksum not OK. |
| `encode(decode(frame))` | Returns the same bytes, for all of them. |
| `frame_length` | 3 for a full connection message, 5 for a full data message, `NEED_MORE` for a partial one or an empty buffer, `INVALID` when the first byte is `00`. |
| `describe` | Gives readable words, for example `ESC/Motor RPM 1700`. |

Also run `python -m tests.test_formatter` and `python -m tests.test_monitor_core`. Both must still pass.

## Step 2.2 Component profiles

**Make:** `components.py`, `tests/test_components.py`

The data-only registry from `STRUCTURE.md` section 6.1: for each component its controls, its feedback readings, and its CSV file name. Helper functions: the controls of a component, its feedback, whether a kind is one of its controls, a `validate(component, kind, value)` that returns ok or a reason, and the CSV file name.

Starting content: ESC/Motor has one control (throttle, answered by RPM) and one reading (RPM). The other three have no controls and no readings yet. You set the throttle's unit and range here.

**Stop and check**

```
python -m tests.test_components
```

| Check | Expected |
|---|---|
| ESC/Motor controls | Exactly one: Throttle. |
| Throttle `expects` | RPM. |
| ESC/Motor feedback | RPM only. |
| Strobes, GPS, Lidar | No controls. Asking for their controls returns an empty list, not an error. |
| `validate` ESC/Motor throttle with a value inside the range | Ok. |
| `validate` throttle outside the range | Refused, with a reason that names the range. |
| `validate` ESC/Motor RPM | Refused: RPM is feedback only. |
| `validate` any kind for GPS | Refused: no user controls defined yet. |
| CSV file names | `strobes.csv`, `gps.csv`, `esc_motor.csv`, `lidar.csv`. |

## Step 2.3 Frame assembler

**Make:** `frame_assembler.py`, `tests/test_frame_assembler.py`

It takes incoming bytes, uses `protocol.frame_length`, and returns whole messages and malformed-data reports. It uses a clock it is given, so tests need not wait.

**Stop and check**

```
python -m tests.test_frame_assembler
```

| Check | Expected |
|---|---|
| A whole message in one chunk | One message. |
| The same message one byte at a time | One message, after the last byte. |
| Two messages in one chunk | Two messages, in order. |
| A junk byte `00` before a message | One message, and one malformed report for the junk. |
| Half a message, then the fake clock moves past `FRAME_TIMEOUT_S` | A malformed "incomplete" report, and the next whole message still decodes. |
| A message with a wrong checksum | Delivered, with checksum not OK. |
| 1000 valid messages cut at random points | All 1000 come out, in order. |

## Step 2.4 Bench core, connection state

**Make:** `bench_core.py`, `tests/test_bench_core.py`

Component state, link codes, last connected, latest values, history, counters, and the events. Tests and echo come in step 2.10.

**Stop and check**

```
python -m tests.test_bench_core
```

| Check | Expected |
|---|---|
| Start | All four components `00`, last connected empty. |
| Connection message `80 04 84` | ESC/Motor becomes `01` and gets a last-connected time. The other three stay `00`. |
| A later connection message with ESC/Motor `11` | Becomes `11`, last connected updated. |
| A data message from ESC/Motor while `01` | Latest RPM is 1700, history has one entry, a `value_updated` event is raised. |
| A data message from GPS while `00` | **Not applied.** A `protocol_error` event is raised, and the history shows a warning. |
| A message with a bad checksum | Counted. Component state unchanged. |
| Link lost | All four go to `00`. Last connected is kept. |
| Events | A listener receives them in the order they happened. |

## Step 2.5 Raw log with traffic in both directions

**Make:** changes to `monitor_core.py`, `models.py` (counters), `ui/log_table.py`, `ui/controls.py`, and the tests in `tests/test_monitor_core.py`

- `monitor_core` keeps **one open row per direction**, so interleaved sent and received chunks do not fragment into tiny rows. It also records the last time seen in each direction.
- Because two rows can now be open at once, the update event can be for a row that is not the newest. `ui/log_table.py` therefore updates rows **by identity** (the row object itself), not "the last row". `ui/controls.py` follows the same rule.

**Stop and check**

```
python -m tests.test_monitor_core
```

| Check | Expected |
|---|---|
| To PC `AB`, then To micro `CD` 10 ms later, then To PC `EF` 10 ms after that | Two rows: To PC `ABEF` and To micro `CD`. |
| A To PC chunk after a 60 ms gap | Starts a new row. |
| Counters | Bytes and messages are counted separately for each direction. Last-seen times are separate per direction. |
| All earlier checks of this test | Still pass. |

Then run the Phase 1 window with the fake source feeding both directions. Pass: both rows appear in the log, and when the older row grows, **that row** updates (not the bottom one).

## Step 2.6 Sending: writer thread and `Connector.send`

**Make:** changes to `serial_link.py` and `main.py`, plus `tests/test_serial_link.py`

- `serial_link.py` gets a **writer thread** with a queue and a write timeout. `write()` only puts bytes on the queue and returns at once. A write that fails or times out is reported exactly like a lost port.
- `Connector.send(data)` in `main.py` records the sent bytes in the raw log as a To micro row **first**, then queues them for the writer. It returns ok or a reason. It refuses when the link is not Connected or the queue is full.

**Stop and check**

```
python -m tests.test_serial_link
```

| Check | Expected |
|---|---|
| Send `ABC` over a loopback port | `ABC` comes back to the reader. |
| Three sends in a row | They are written in the same order. |
| The port's write is slow (0.5 s) | `write()` still returns in under 10 ms, and reading is not blocked. |
| A write raises an error | `on_lost` is called once, the queue is cleared, and later sends are refused. |
| Send while closed | Refused with a reason. Nothing is written. |
| Send with a full queue | Refused with a reason. |
| Raw log after a send | A To micro row with those bytes is there **before** any reply row. |

## Step 2.7 Commands

**Make:** `commands.py`, `tests/test_commands.py`

`preview(component, kind, value)` returns the bits and bytes without sending. `send_value(component, kind, value)` checks the rules (link code, component profile, range), encodes, records and sends. It returns ok, or the reason for refusing.

**Stop and check**

```
python -m tests.test_commands
```

| Check | Expected |
|---|---|
| Throttle to ESC/Motor with link `10` or `11` | Accepted. The bytes sent equal the bytes from `preview()` for the same input. |
| Throttle to ESC/Motor with link `01` | **Refused**, with a reason. Nothing is written. |
| Throttle to ESC/Motor with link `00` | Refused. |
| Send while the link is not Connected | Refused. |
| RPM sent to the ESC/Motor | Refused: RPM is feedback only. |
| Throttle outside its range | Refused, with the range in the reason. |
| Anything sent to GPS, Strobes or Lidar | Refused: no user controls defined yet. |
| A value that `protocol.encode` rejects | Refused with a readable reason. Nothing is written. |
| A full writer queue | Refused. |
| After an accepted send | The sent message is in the bench history with direction To micro. |

## Step 2.8 Component CSV files

**Make:** `component_log.py`, `tests/test_component_log.py`, and the `.gitignore` additions `data/*.csv` and `data/bench_state.json`

Four CSV files, one per component, written as data arrives (`STRUCTURE.md` section 11.9). The test uses a temporary folder and a fake clock.

**Stop and check**

```
python -m tests.test_component_log
```

| Check | Expected |
|---|---|
| Start | `strobes.csv`, `gps.csv`, `esc_motor.csv` and `lidar.csv` exist, each with the header and no rows. |
| A received RPM message for the ESC/Motor | One row in `esc_motor.csv` only. Direction To PC, information RPM, the value, the raw hex, checksum yes. The other three files are unchanged. |
| A sent throttle message | One row in `esc_motor.csv`, direction To micro, with a `test_id`. The feedback row for that test carries the same `test_id`. |
| A connection message that changes only the ESC/Motor's code | One `link` row in `esc_motor.csv`. No rows in the other three. |
| A bad checksum and an echo | Both are written, and flagged. |
| Run again with the same files | The header is not written twice. New rows have a different `session`. |
| The file is locked (simulated permission error) | No crash. The rows are held, one status message is raised, and after the lock is released all held rows are written in order. |
| More held rows than `COMPONENT_CSV_BUFFER_MAX` | The oldest are dropped and counted. |
| Flush | Rows reach the disk within `COMPONENT_CSV_FLUSH_S`, and on close. |
| Reading a file back with Python's `csv` module | Every row has the same number of columns as the header. |

## Step 2.9 Fake microcontroller, runtime, and console run

**Make:** `tests/fake_microcontroller.py`, `bench_runtime.py`, `bench_cli.py`

- The fake micro has the same read, write and close interface as a serial port, so `serial_link` and the writer thread run against it unchanged. At start it sends a connection message (ESC/Motor `11`). When it receives a throttle value it replies with RPM after a short delay. Options: `silent` (never replies), `echo`, `bad checksum`, `half message`, and the ESC/Motor's link code.
- `bench_runtime.py` builds the assembler, bench core, commands and component log and connects them. The serial threads put events on a queue, and `process()` applies them on the calling thread.
- `bench_cli.py` options: `--fake`, `--silent`, `--esc-link CODE` (the fake micro's ESC/Motor link code, for example `01`), `--send COMPONENT KIND VALUE` (for example `--send esc throttle 40`), `--send-raw "HEX BYTES"`, `--seconds N`. Without `--fake` it uses the real converter.

**Stop and check**

```
python bench_cli.py --fake --send esc throttle 40 --seconds 3
```

Pass: the console shows, in this order:

1. The link connected.
2. A To PC connection message, with ESC/Motor at `11`.
3. A To micro message with its bits (the throttle value sent).
4. A To PC data message (the micro's feedback, RPM) and the updated latest value.
5. The program ends cleanly after 3 seconds.

Then open `data/esc_motor.csv`. Pass: it holds a `link` row, the To micro throttle row, and the To PC RPM row, in that order, with the same `test_id` on the last two. The other three CSV files have no data rows.

Then run:

```
python bench_cli.py --fake --esc-link 01 --send esc throttle 40 --seconds 3
```

Pass: the console prints that the send was **refused** and why (the link allows receiving only).

## Step 2.10 Tests, timeouts, and echo

**Make:** additions to `bench_core.py` and `bench_runtime.py`, and to `tests/test_bench_core.py`

**Stop and check**

```
python -m tests.test_bench_core
```

| Check | Expected |
|---|---|
| A throttle value is sent | A pending test exists for that component and control. |
| RPM feedback arrives within `REPLY_TIMEOUT_S` | The test is **passed**, with its duration. |
| A feedback kind the control does not expect (checked with a test profile that has an extra reading) | Applied as a reading, but it does **not** close the test. |
| No feedback, then `tick()` after `REPLY_TIMEOUT_S` | The test is **no reply**. |
| Two sends before any reply | Two pending tests. Feedback closes the **oldest** first. |
| Counts | Total, passed and no reply are right after a mix of results. |
| Previous-test summary | After a test ends, the summary holds its value sent, feedback, outcome, duration and time. |
| A received copy of the last sent message within `ECHO_WINDOW_S` | Marked **echo**. Not applied to state. Not counted as feedback. The echo counter goes up. |
| The same bytes after the window | Treated as a normal message. |
| Link lost with tests pending | They end as no reply at once. |

Console proof:

```
python bench_cli.py --fake --send esc throttle 40 --seconds 3
python bench_cli.py --fake --silent --send esc throttle 40 --seconds 4
```

Pass: the first ends with the test **passed**, the second with **no reply** after about 2 seconds.

## Step 2.11 Series for the analysis panel

**Make:** `series_store.py`, `tests/test_series_store.py`, and the hook in `bench_core`

**Stop and check**

```
python -m tests.test_series_store
```

| Check | Expected |
|---|---|
| Throttle sent and RPM received for the ESC/Motor | Two separate series. |
| `available_series` | Lists only the kinds and sources that have data. |
| More than `SERIES_MAX_POINTS` points | The oldest are dropped. The newest are kept. |
| `stats` | Latest, minimum, maximum, average and count are right for a known set of points. |
| An empty series | Returns empty results, not an error. |

## Step 2.12 Navigator

**Make:** `navigator.py`, `tests/test_navigator.py`

**Stop and check**

```
python -m tests.test_navigator
```

| Check | Expected |
|---|---|
| Start | Overview, nothing selected. |
| A connection message makes **one** component newly connected | Focus that component. |
| It makes **several** newly connected | Stay on the Overview and mark those components. |
| A repeat connection message for a component that was already connected | No focus change. |
| On a component screen, another component connects | No switch. That component gets a badge. |
| The user opens a component, then Back | Manual choice wins, and the badge clears when that component is opened. |

## Step 2.13 Saved state

**Make:** `bench_store.py`, `tests/test_bench_store.py`, and the load and save calls in `bench_runtime.py`

**Stop and check**

```
python -m tests.test_bench_store
```

| Check | Expected |
|---|---|
| Save, then load | Last connected, tests list and previous-test summaries come back unchanged. |
| More than `TEST_HISTORY_MAX` tests | Only the newest are kept. |
| A missing file | Starts empty. No error. |
| A damaged file (not valid JSON) | Starts empty. No error. |
| A crash during saving | The old file is still whole, because a temporary file is written and then renamed. |

Console proof: run `python bench_cli.py --fake --send esc throttle 40 --seconds 3`, then run it again with no send. Pass: the second run reports the ESC/Motor's last connected time and previous test from the first run.

## Step 2.14 Hardware

Two checks, in this order. The converter channel is `CONVERTER_CHANNEL` in `config.py`.

**Make:** nothing new.

### A. Loopback, no microcontroller

Join the TX and RX pins of the converter's channel with a jumper wire. This tests the wire, the writer, the reader, the assembler and echo marking.

```
python bench_cli.py --send-raw "20 80 06 A4 02" --seconds 3
```

Pass:

| Check | Expected |
|---|---|
| Sent | A To micro message with those bytes. |
| Returned | A To PC message with the **same** bytes, marked **echo**. |
| Decoded | `ESC/Motor RPM 1700`, checksum OK. |
| State | No component changes. No test passes. The echo counter is 1. |
| `data/esc_motor.csv` | Holds both rows, the second flagged as an echo. |

Also send the connection message `80 04 84` the same way. Pass: it comes back as an echo and every link code stays `00`. A loopback cannot create a real connection, because echoes are never applied.

### B. The real microcontroller

Run with the motor unloaded, the propeller or load removed, and everyone clear of it. Start with a low throttle.

```
python bench_cli.py --seconds 30
```

| Check | Expected |
|---|---|
| The micro sends its connection message | The link codes print for the components it reports. |
| Throttle to the ESC/Motor when it is `10` or `11` | The message goes out. The micro's feedback (RPM) comes back. The test is passed. |
| Throttle when the ESC/Motor is `01` | Refused with a reason. |
| `data/esc_motor.csv` | Holds the link row, the throttle sent, and the feedback readings. |
| Unplug the cable | Every component goes to `00`. Last connected is kept. |
| Plug it back in | It connects again without restarting the program. |

If a message is not understood, fix `protocol.py`. Nothing else should need to change.

## Step 2.15 Edge cases

**Make:** no new files. Adjust the files that own the behaviour. This includes the busy-port message and retry that was left from Phase 1.

**Stop and check each one before the next**

| Check | Expected |
|---|---|
| Cable already in when the program starts | Connects without replugging. |
| Port open in another program | State Error, a `status_message` that the port is busy, and the app **retries every `PORT_RETRY_S`**. After the other program closes, it connects without replugging. |
| Unplug while sending | The failed write is a lost port. Components go to `00`. Pending tests end as no reply. |
| A message arriving in pieces | One message. |
| Junk between messages | Dropped and counted. The next message still decodes. |
| Half a message, then silence | Dropped after `FRAME_TIMEOUT_S`, counted as malformed. |
| Bad checksum | Shown, counted and written to the component's CSV, flagged. State unchanged. |
| Data from a component whose link is `00` or `10` | Warning. Not applied. |
| A component's CSV file open in Excel | The app keeps running. Rows are held and written once the file is closed. |
| A fast stream (the fake micro at about 500 messages a second for 30 seconds) | Memory stays bounded and the console keeps up. |
| Two sends before the first reply | Two pending tests, closed in order. |
| A damaged state file | Starts empty. |

---

# Phase 3: Frontend

Start this phase only when every Phase 2 step passes. The screens only draw what the backend publishes. `python main.py --fake` runs the app against the fake micro, so no hardware is needed.

## Step 3.1 Screen container and wiring

**Make:** changes to `ui/app_window.py` and `main.py`

- `app_window.py` becomes a container that shows one screen at a time: Overview, Component, and the Phase 1 raw link view.
- Its 50 ms poll calls `runtime.process()` and `tick()`.
- `main.py` builds the runtime and accepts `--fake`.

**Stop and check**

```
python main.py --fake
```

Pass: the window opens. The raw link view works as in Phase 1 and shows the fake micro's connection message and its feedback, both directions. Closing the window ends the program cleanly and flushes the CSV files.

## Step 3.2 Overview with four cards

**Make:** `ui/component_card.py`, `ui/overview_screen.py`

**Stop and check**

| Check | Expected |
|---|---|
| Open the app | A 2x2 grid with Strobes, GPS, ESC/Motor and Lidar. |
| Before any connection | Each card shows link `00`, "No connection", "Never connected", 0 tests performed, no previous test. The window looks finished, not like an empty form. |
| With the fake micro | The ESC/Motor card shows `11` (both directions), a last-connected time, and tests performed and previous-test summary after a send. |
| Cable unplugged | Every card goes back to `00`. |

## Step 3.3 Navigation

**Make:** the wiring between `navigator.py` and the screens, and a plain placeholder component screen (the component name and a Back button)

**Stop and check**

| Check | Expected |
|---|---|
| One component connects | The window switches to that component's screen. |
| Several connect at once | It stays on the Overview and lights those cards. |
| Another component connects while you are on a component screen | No switch. The Overview card shows a badge. |
| Click a card, then Back | Both work, and manual choice always wins. |

## Step 3.4 Component screen: the left panel

**Make:** `ui/component_screen.py` (left panel)

**Stop and check:** the screen shows the little PC for the component and its information: link code in words, last connected, tests performed, and the previous-test summary. They follow the backend when a connection message arrives.

## Step 3.5 Controls, feedback and sending

**Make:** the middle panel of `ui/component_screen.py`

The controls and readings are built from the component's profile in `components.py`.

**Stop and check**

| Check | Expected |
|---|---|
| Open the ESC/Motor | A throttle control, and a live RPM reading. |
| Change the throttle value | The bits shown change as you change it, and equal what `preview()` returns. |
| Send, with the ESC/Motor at `10` or `11` | A To micro entry, then the micro's feedback as a To PC entry, with arrows. The RPM reading updates. A test result shows passed or no reply. |
| Send, with the ESC/Motor at `01` | The Send control is disabled or refuses with the reason on screen. |
| A value outside the range | The reason is shown. Nothing is sent. |
| Open Strobes, GPS or Lidar | "No user controls defined yet", and no send control. Received data still shows. |
| Run against `--silent` | The test ends as no reply after about 2 seconds. |

## Step 3.6 Message strip

**Make:** `ui/message_strip.py`

**Stop and check:** the latest messages, sent and received, appear in binary with the PDF's field colours, an arrow for direction, and a checksum mark. A bad checksum shows in red and an echo is marked as an echo.

## Step 3.7 Analysis panel

**Make:** the right panel of `ui/component_screen.py`

**Stop and check**

| Check | Expected |
|---|---|
| Open the ESC/Motor after a few sends | A list of the available series (Throttle sent, RPM received). |
| Pick RPM received, and Throttle sent | Each is plotted, and they update as values arrive. |
| Statistics | Latest, minimum, maximum, average and count match the series. |
| A component with no data | A quiet sentence in place of the plot. |

## Step 3.8 Frontend edge cases

**Make:** no new files.

| Check | Expected |
|---|---|
| Unplug while on a component screen | The screen stays usable. The link shows `00` and Send is disabled. |
| Resize to the minimum | Nothing is clipped or overlapping. |
| A fast stream | The window keeps moving. |
| Restart the app | Last connected and the previous-test summaries are still on the cards. |
| After a run | `data/strobes.csv`, `data/gps.csv`, `data/esc_motor.csv` and `data/lidar.csv` exist, and the ESC/Motor's holds that run's rows. |
| The raw link view | Still correct, and the Phase 1 checks still pass. |

---

# Phase 4: Documents

## Step 4.1 README

**Make:** update `README.md`

Write how to install from `requirements.txt`, how to start (`python main.py`, and `python main.py --fake` without hardware), how to run the console tools, how to run the tests, and the settings a user changes (`CONVERTER_CHANNEL`, baud rate). State that the app reads **and sends**, describe the four component CSV files, and add the motor safety note.

**Stop and check:** follow the README yourself from a new terminal. The app starts using only those steps.

## Step 4.2 Report

**Edit:** `report/report.md`

Add the files each section needs: window pictures in `report/figures/screenshots/`, the PC to micro drawing in `report/figures/diagrams/`, and any log or component CSV you discuss copied from `logs/` or `data/` into `report/evidence/`.

**Stop and check:** every heading has a paragraph, every picture mentioned is in the matching folder, and the write-up matches the running app.

---

# Files on one page

| Step | Files you make or change | Stop when |
|---|---|---|
| 2.1 | `config.py`, `models.py`, `protocol.py`, `tests/test_protocol.py` | Both PDF examples decode and round trip, throttle encodes |
| 2.2 | `components.py`, `tests/test_components.py` | ESC/Motor has throttle and two readings, the others none |
| 2.3 | `frame_assembler.py`, `tests/test_frame_assembler.py` | Pieces, joined messages and junk all give whole messages |
| 2.4 | `bench_core.py`, `tests/test_bench_core.py` | Connection messages move the link codes |
| 2.5 | `monitor_core.py`, `ui/log_table.py`, `ui/controls.py` | Two directions give separate rows, the right row updates |
| 2.6 | `serial_link.py`, `main.py`, `tests/test_serial_link.py` | A write never blocks, a failed write is a lost port |
| 2.7 | `commands.py`, `tests/test_commands.py` | Link-code, profile and range rules refuse sends |
| 2.8 | `component_log.py`, `tests/test_component_log.py`, `.gitignore` | Four CSV files, each with only its own component's rows |
| 2.9 | `tests/fake_microcontroller.py`, `bench_runtime.py`, `bench_cli.py` | Console: connect, throttle, RPM feedback, CSV rows |
| 2.10 | `bench_core.py`, `bench_runtime.py` | Passed, no reply, unexpected feedback and echo all work |
| 2.11 | `series_store.py`, `tests/test_series_store.py` | Series and statistics are right |
| 2.12 | `navigator.py`, `tests/test_navigator.py` | One focuses, several stay, badges |
| 2.13 | `bench_store.py`, `tests/test_bench_store.py` | State survives a restart |
| 2.14 | none | Loopback echo, then the real micro |
| 2.15 | none | The edge cases pass |
| 3.1 | `ui/app_window.py`, `main.py` | `python main.py --fake` opens and runs |
| 3.2 | `ui/component_card.py`, `ui/overview_screen.py` | Four cards follow the backend |
| 3.3 | navigation wiring | Focus, stay and badge behave |
| 3.4 | `ui/component_screen.py` | The left panel follows the component |
| 3.5 | `ui/component_screen.py` | Throttle control, readings, send and feedback work on screen |
| 3.6 | `ui/message_strip.py` | Coloured binary with direction and checksum |
| 3.7 | `ui/component_screen.py` | Series are plotted with statistics |
| 3.8 | none | The frontend edge cases pass |
| 4.1 | `README.md` | The app starts from the README alone |
| 4.2 | `report/report.md` and the figures | The write-up matches the running app |
