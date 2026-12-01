# Protocol monitor: test bench structure (two-way)

A Python desktop app between the PC and a test-bench microcontroller, through the CH344 protocol converter.

It started as a read-only link monitor (Phase 1, finished). It is now a **two-way test bench**: the PC receives and sends messages in a structured binary format, shows the state of four components (Strobes, GPS, ESC/Motor, Lidar), lets the user send values, and shows the microcontroller's feedback.

The message format and the screens come from the document *Test Bench - Monitor Interface* (`testbench.pdf`). The byte-level structuring lives in `protocol.py`, which the project owner writes. The monitor only calls it.

## 1. Phases

| Phase | What | State |
|---|---|---|
| 1 | Raw link monitor: connection status, bytes in hex and text, counters, pause, save, clear | Done (old build steps 1 to 12) |
| 2 | **Backend** for the test bench: protocol layer, sending, component state, tests, series, navigation, persistence, console run | This document, section 10 |
| 3 | **Frontend**: 2x2 overview, component event screen, analysis panel | Specified in section 11, built after Phase 2 passes |

Phase 2 is built and proven in a console (`bench_cli.py`) before any new screen exists.

## 2. Scope

- The app **reads and sends**. The old rule "this app only reads" and "no send box" no longer applies.
- **Nothing is sent automatically.** Every message sent is one user action.
- A send is refused unless the link is Connected **and** the component's link code allows the PC to send (section 5.5).
- Sending values to an ESC/Motor can spin a real motor, and strobes can light. Test with the motor unloaded and clear of people.
- The raw link view from Phase 1 stays as a debug view of the exact bytes.
- Only the USB/COM link between the PC and the converter is monitored. Other converter channels are out of scope.

## 3. Stack

| Piece | Choice | Job |
|---|---|---|
| Serial port | `pyserial` | List ports, open, read, write |
| Window | `customtkinter` | Screens, light theme from `ui/theme.py` |
| Background I/O | `threading` | One reader thread, one writer thread |
| Handoff | `queue.Queue` | Carry events from the serial threads to the UI thread |
| Settings | `config.py` | Link settings, timeouts, limits, file paths |
| Saved state | JSON in `data/` | Last connected, tests performed, previous test summaries |
| Saved logs | CSV in `logs/` | Export of the raw log |

## 4. The link

```
[ PC ] <== USB / COM ==> [ CH344 converter, channel A-D ] <== TTL ==> [ Microcontroller ] --> Motor/ESC, GPS, Lidar, Strobes
```

- The CH344 shows up as four COM ports with the same USB IDs. `CONVERTER_CHANNEL` in `config.py` picks the channel by its USB position, so it still works when Windows changes the COM numbers.
- Default link settings: `9600 8N1`. Both sides must match.

## 5. Message format (from the PDF)

Every message is a list of 8-bit parts. In the PDF the leftmost bit is the first bit. This document treats the first bit as the most significant bit, which is the reading that makes the PDF's own examples work.

### 5.1 Parts

| Part | Size | Meaning |
|---|---|---|
| Header | 8 bits | First bit marks a connection message. Next bits name the component the message is about. |
| Package | 8 bits | Four 2-bit link codes, one per component. |
| Information | 8 bits | What the value is: RPM or BERP. |
| Value | not stated in the PDF | For example the throttle value or the RPM value. |
| Checksum | 8 bits | The PDF does not say how it is calculated. |

### 5.2 Header bits

| Bit (left to right) | Meaning |
|---|---|
| 1 | Connection message |
| 2 | GPS value |
| 3 | ESC/Motor |
| 4 | Lidar |
| 5 | Strobes |
| 6 to 8 | Not defined in the PDF (reserved) |

### 5.3 Package pairs

| Bits (left to right) | Component |
|---|---|
| 1 to 2 | Strobes |
| 3 to 4 | GPS |
| 5 to 6 | ESC/Motor |
| 7 to 8 | Lidar |

The header and the package list the components in a different order. This is taken as written in the PDF.

### 5.4 Information bits

| Bit | Meaning |
|---|---|
| 1 | RPM |
| 2 | BERP (spelled as in the PDF) |
| 3 to 8 | Not defined (reserved) |

### 5.5 Link codes

| Code | State | Direction | PC receives | PC may send |
|---|---|---|---|---|
| `00` | No connection | None | no | no |
| `01` | Connected | Only the PC receives, it does not send | yes | **no** |
| `10` | Connected | Only the PC sends, nothing comes back | no | yes |
| `11` | Connected | Both receive and send | yes | yes |

### 5.6 The two kinds of message

| Case | Layout | Example | Meaning |
|---|---|---|---|
| **1. Connection** | Header, Package, Checksum | `[10000000][00000100][cs]` | Connection message. Package pairs are `00 00 01 00`, so the ESC/Motor is `01`: connected, the PC receives. |
| **2. Component data** | Header, Information, Value, Checksum | `[00100000][10000000][1700][cs]` | Header names the ESC/Motor, information is RPM, value is 1700. |

### 5.7 What `protocol.py` owns

| Function | Job |
|---|---|
| `frame_length(buffer)` | Length of the first complete message at the start of the buffer. Returns `NEED_MORE` when the start looks valid but is incomplete, and `INVALID` when the first byte cannot start a message. |
| `decode(frame)` | Bytes to a `Message` (kind, component, link codes, information, value, checksum OK or not). |
| `encode(message)` | A `Message` to bytes, including the checksum. Raises `ValueError` for a value it cannot encode. |
| `checksum(payload)` | The checksum of the bytes before it. |
| `describe(message)` | A plain-words summary, for example `ESC/Motor RPM 1700`. |
| Constants | Bit masks, component names, link codes. |

**Placeholder first.** Until the real byte structuring exists, `protocol.py` is a placeholder with the same functions, so the whole app runs end to end. Placeholder choices, all to be replaced:

| Choice | Placeholder |
|---|---|
| Bytes on the wire | Raw bytes, not text characters |
| Connection message | 3 bytes: header, package, checksum |
| Data message | 5 bytes: header, information, value (2 bytes, big-endian, unsigned), checksum |
| Checksum | XOR of the bytes before it |

Changing the real format later touches `protocol.py` only. Nothing else in the monitor knows the byte layout.

## 6. Folder layout

```
protocol_monitor/
  STRUCTURE.md            this document
  BUILD_ORDER.md          what to build, in order, with a check for each step
  README.md               how to install and run
  main.py                 starts the window app
  bench_cli.py            NEW  console run of the whole backend, no window
  config.py               settings (extended)
  models.py               CHANGED  adds Component, LinkCode, InfoKind, Message, TestRecord
  formatter.py            bytes -> hex and readable text (Phase 1)
  port_watcher.py         finds the converter's COM port (Phase 1)
  serial_link.py          CHANGED  opens the port, reads, and now writes on its own thread
  monitor_core.py         CHANGED  raw log, one open row per direction (Phase 1)
  protocol.py             NEW  byte structuring (owner writes; placeholder first)
  frame_assembler.py      NEW  cuts the byte stream into whole messages
  bench_core.py           NEW  owner of component state, tests and counters
  commands.py             NEW  preview and send a value, with the link-code rules
  series_store.py         NEW  time series and statistics for the analysis panel
  navigator.py            NEW  which screen is showing, and why
  bench_store.py          NEW  saves and loads last connected, tests and summaries
  bench_runtime.py        NEW  wires the backend together and drains the event queue
  ui/
    theme.py              colours, fonts, spacing (Phase 1)
    app_window.py         the window (becomes a screen container in Phase 3)
    status_bar.py  diagram_panel.py  log_table.py  controls.py  counters.py     raw link view (Phase 1)
    overview_screen.py    Phase 3  2x2 component cards
    component_card.py     Phase 3  one card
    component_screen.py   Phase 3  event screen: component, feedback, analysis panel
    message_strip.py      Phase 3  coloured binary of the latest messages
  data/                   bench_state.json (not committed)
  logs/                   saved raw logs (not committed)
  report/                 the write-up, kept apart from the code
  tests/
    test_formatter.py  test_monitor_core.py  fake_source.py                     Phase 1
    test_protocol.py  test_frame_assembler.py  test_bench_core.py
    test_commands.py  test_series_store.py  test_navigator.py  test_bench_store.py
    fake_microcontroller.py   a pretend micro for building without hardware
```

## 7. What each file does

| File | Responsibility |
|---|---|
| `main.py` | Creates the watcher, the connector, the cores and the window. Starts the watcher and the UI loop. |
| `bench_cli.py` | Runs the backend in a console, against the fake micro or the real port. Prints events. Proves Phase 2 with no window. |
| `config.py` | Settings only. No logic. |
| `models.py` | Shapes and names. No behaviour. |
| `formatter.py` | Bytes to hex string and readable string. |
| `port_watcher.py` | Reports when the converter's port appears or disappears. Never opens it. |
| `serial_link.py` | Opens and closes the port. A reader thread reports bytes. A **writer thread** takes bytes from a queue and writes them, with a write timeout. A failed write is reported like a lost port. Never formats, decodes or decides. |
| `monitor_core.py` | Raw log: direction, rows, counters, Idle, Active and Timeout. Keeps one open row per direction so two-way traffic does not fragment. |
| `protocol.py` | Section 5.7. |
| `frame_assembler.py` | Takes the incoming byte stream and uses `protocol.frame_length` to cut whole messages. Handles messages in pieces, several in one read, and junk between messages. Discards a half message after `FRAME_TIMEOUT_S`. Reports malformed data. |
| `bench_core.py` | The only owner of component state (section 10). Applies received and sent messages, runs tests, counts errors, and raises events. |
| `commands.py` | `preview()` returns the bits and bytes for a component, information kind and value without sending. `send_value()` checks the rules, encodes and sends. Returns ok or a reason for refusing. |
| `series_store.py` | Bounded time series per component, information kind and source (received or sent), plus statistics. |
| `navigator.py` | The active screen (Overview or one component), the selected component and badges (section 10.6). |
| `bench_store.py` | Saves and loads the persistent part of the state to `data/bench_state.json`. |
| `bench_runtime.py` | Builds the assembler, core, commands, series, navigator and store and connects them. Receives events from the serial threads in a queue and applies them on the UI thread (`process()`). |
| `ui/*` | Display what the backend publishes. Never open a port and never decode bytes. |
| `tests/fake_microcontroller.py` | A fake micro with the same read, write and close interface as a serial port, so `serial_link` runs against it unchanged. It sends connection messages, answers values, and can go silent, echo, send a bad checksum or send half a message. |

## 8. Rules between files

- The UI displays what the backend publishes. It never opens a COM port and never decodes bytes.
- `serial_link` moves bytes and reports events. It never decodes, formats or chooses a state.
- `protocol.py` is the only file that knows the byte layout.
- `bench_core` is the only place that stores component state, tests and counters. `monitor_core` is the only place that stores the raw log.
- **Threading.** The reader and writer threads only move bytes and put events on a queue. Everything else (assembler, `bench_core`, `commands`, `series_store`, `navigator`, `bench_store`, and the window) runs on one thread, the UI thread, so these files need no locks. `monitor_core` keeps its lock because it is also called from the reader thread.
- Modules talk through events (section 10.9) and plain method calls. They do not reach into each other's state.
- Colours and fonts live in `ui/theme.py` only.

## 9. Data shapes (`models.py`)

| Model | Fields |
|---|---|
| `Component` | Strobes, GPS, ESC/Motor, Lidar |
| `LinkCode` | `NONE` 00, `RECEIVE_ONLY` 01, `SEND_ONLY` 10, `BOTH` 11, with `pc_receives` and `pc_sends` |
| `InfoKind` | RPM, BERP |
| `MessageKind` | Connection, Data |
| `Direction` | To PC, To micro, Both. The old "To converter" now reads "To micro", because the converter is only the wire. Messages always have one direction. Both appears only as a link code and a live indicator. |
| `Message` | kind, direction, time, raw bytes, checksum OK, checksum value, echo flag. A connection message adds the link code of each component. A data message adds the component, information kind and value. |
| `TestRecord` | component, information kind, value sent, feedback value, time sent, time replied, duration, outcome (passed or no reply) |
| Component state | link code, last connected, latest value per information kind, message history, tests performed (total, passed, no reply), summary of the previous test |
| Counters | messages and bytes each way, bad checksums, malformed frames, echoes |

## 10. Backend behaviour

### 10.1 Receiving

```
reader thread -> queue -> UI thread: raw log (monitor_core) and frame_assembler
frame_assembler -> protocol.decode -> bench_core -> events
```

- The raw log always shows the exact bytes, whether or not they form a valid message.
- A bad checksum or malformed frame is shown, counted, and **never changes component state**.
- A connection message sets the link code of all four components and the last-connected time of every component that is not `00`.
- A data message updates the component's latest value, history and series, but only if its link code lets the PC receive (`01` or `11`). Otherwise it is logged with a warning and not applied.
- If the cable is pulled, every component goes to `00`. Last connected is kept.

### 10.2 Sending

1. The user picks the component, information kind and value.
2. `preview()` shows the bits and bytes, without sending.
3. `send_value()` checks the rules (10.3), calls `protocol.encode`, then **records the sent message first** and only then queues the bytes for the writer thread. This keeps the order right: a fast reply can never appear above the message that caused it.
4. It opens a pending test (10.4).

### 10.3 Rules for sending

A send is **refused with a reason** (nothing is written) when:

- the link is not Connected
- the component's link code does not allow the PC to send (`00` or `01`)
- `protocol.encode` cannot encode the value
- the writer queue is full

### 10.4 Tests

A **test** is a value sent to a component plus the microcontroller's feedback.

- A pending test is created when a value is sent.
- Feedback is the next received data message from the same component and information kind. It is matched to the **oldest** pending test of that component and kind.
- Outcome **passed** when feedback arrives within `REPLY_TIMEOUT_S`, otherwise **no reply**. The feedback value is stored but not compared with the value sent, because the PDF does not say how they relate.
- `tick()` (about every 50 ms) closes the tests that timed out.
- Each component keeps total, passed and no-reply counts and the summary of its previous test: value sent, feedback, outcome, duration and time. These feed the overview card ("tests performed", "summary of previous test").

### 10.5 Echo

With a TX-to-RX jumper (loopback), or a micro that echoes, the PC receives its own message. A received message with the same bytes as the last sent message, within `ECHO_WINDOW_S`, is marked **echo**. Echoes are shown in the log, counted, and **not applied** to component state or tests.

### 10.6 Navigation

| Event | Result |
|---|---|
| A connection message makes exactly **one** component newly connected (its code went from `00` to something else) | Focus that component: open its event screen. |
| It makes **several** newly connected | Stay on the Overview, light those cards, and let the user pick. |
| The user is on a component screen and **another** component connects | No switch. A badge appears on that card, so the screen does not jump while the user interacts. |
| The user clicks a card or Back | Manual choice always wins. |

### 10.7 Series for the analysis panel

| Function | Returns |
|---|---|
| `available_series(component)` | The information kinds that have data, each as received or as sent |
| `series(component, kind, source)` | Time and value points, at most `SERIES_MAX_POINTS` |
| `stats(component, kind, source)` | Latest, minimum, maximum, average, count and rate |

### 10.8 Persistence

`data/bench_state.json` holds, per component, the last-connected time, the tests list (at most `TEST_HISTORY_MAX`) and the previous-test summary. It is saved when a test finishes and when a component connects, written to a temporary file and then renamed, so a crash cannot leave half a file. A missing or damaged file is treated as empty and never stops the app.

### 10.9 Events the frontend will use

| Event | Raised when |
|---|---|
| `link_state` | The connection state changes |
| `component_changed` | A link code, last connected or counts change |
| `message_added` | Any message, sent or received, decoded or not |
| `value_updated` | A latest value changes |
| `test_started` / `test_finished` | A value is sent / a test ends |
| `focus_component` | The navigator wants a component screen |
| `protocol_error` | Bad checksum, malformed frame, or data from a component that may not send |
| `series_updated` | A series gets a point |
| `status_message` | A short note for the user (port busy, send refused, and so on) |

### 10.10 Edge cases

| Case | Behaviour |
|---|---|
| Cable already in at start | Same path as a new plug-in. |
| Unplug while sending | The failed write is a lost port. Components go to `00`. The pending tests end as no reply. |
| Port in use by another program | State Error, a message on screen, and the app retries every `PORT_RETRY_S`. |
| Message split across reads | The assembler waits for the rest. |
| Several messages in one read | The assembler returns each one. |
| Junk between messages | Dropped, counted and shown in the raw log. |
| Half message, then silence | Dropped after `FRAME_TIMEOUT_S`, counted as malformed. |
| Data from a `00` or `10` component | Warning, not applied. |
| Fast stream | Row and history limits keep the window responsive. |
| Corrupt state file | Start empty. |
| Two sends before the first reply | Two pending tests. Feedback matches the oldest first. |

## 11. Screens (Phase 3 spec)

The theme from Phase 1 is reused: light page `#F4F6F8`, white cards, Segoe UI, Consolas for bytes, and the state colours. Each screen shows only what the backend publishes.

### 11.1 Overview (first screen)

Opens when the app starts. A 2x2 grid with one card per component.

```
+--------------------+--------------------+
| Strobes            | GPS                |
| link 00  No conn.  | link 01  Receiving |
| last connected ... | last connected ... |
| tests performed .. | tests performed .. |
| previous test ...  | previous test ...  |
+--------------------+--------------------+
| ESC/Motor          | Lidar              |
| ...                | ...                |
+--------------------+--------------------+
```

Each card shows: the component, its link code and direction wording, **last time connected**, **tests performed**, and a **summary of the previous test**. A badge marks a component that connected while the user was elsewhere. Clicking a card opens its event screen.

### 11.2 Component (event) screen

Opens when a connection message focuses a component (10.6), or when the user clicks a card.

```
+-----------+-------------------------------+--------------------------+
| little PC | Messages                      | Analysis                 |
| of this   |  -> To micro  value sent      |  series to plot          |
| component |  <- To PC     feedback        |  (RPM, BERP, sent, recv) |
|           |                               |  latest, min, max, avg   |
| info:     | Send: [kind] [value] [Send]   |  some info               |
|  link     | bits shown as you choose      |                          |
|  last conn|                               |                          |
+-----------+-------------------------------+--------------------------+
| message strip: latest messages in binary, fields coloured as in the PDF   |
+---------------------------------------------------------------------------+
```

- **Left:** the little PC for this component, and its information (link code, last connected, tests).
- **Middle:** the values sent and the microcontroller's feedback, as a conversation with direction arrows, and the controls to send a value. The bits update as the user changes the selection.
- **Right:** the analysis panel: a choice of series to plot, plus statistics and some information.
- **Message strip:** the latest messages in binary with the PDF's colours, an arrow for direction, and a checksum mark.
- Arrows: green right for to micro, green left for to PC, as in the PDF.
- A Back control returns to the Overview.

The exact panel layout is to be confirmed when Phase 3 starts.

### 11.3 Raw link view

The Phase 1 window (status bar, diagram, hex and text log, counters) stays available as a debug view.

## 12. Config additions

| Setting | Default | Meaning |
|---|---|---|
| `FRAME_TIMEOUT_S` | 0.5 | Discard a half message after this long |
| `REPLY_TIMEOUT_S` | 2.0 | A test with no feedback after this long is "no reply" |
| `ECHO_WINDOW_S` | 0.5 | A received copy of the last sent message within this time is an echo |
| `WRITE_TIMEOUT_S` | 1.0 | A write that takes longer counts as a lost port |
| `SEND_QUEUE_MAX` | 100 | Most messages waiting to be written |
| `PORT_RETRY_S` | 2.0 | Delay between retries when the port is busy |
| `SERIES_MAX_POINTS` | 5000 | Points kept per series |
| `TEST_HISTORY_MAX` | 200 | Tests kept per component on disk |
| `MESSAGE_HISTORY_MAX` | 500 | Messages kept per component in memory |
| `BENCH_STATE_FILE` | `data/bench_state.json` | Where the persistent state is saved |

## 13. Testing approach

- Every backend file gets a test that runs with **no hardware and no window**.
- Time-dependent tests use a **fake clock**, so a 2 second timeout is checked instantly.
- `tests/fake_microcontroller.py` lets `serial_link`, the writer thread and the whole chain run unchanged against a pretend micro.
- `bench_cli.py` is the console proof of the backend.
- The hardware checks come last: a loopback on the converter channel, then the real microcontroller.

## 14. Locked defaults and open items

| Decision | Value |
|---|---|
| Language | Python |
| GUI | `customtkinter`, light theme |
| Serial library | `pyserial` |
| Converter channel | `CONVERTER_CHANNEL` in `config.py` |
| Link settings | `9600 8N1` |
| Who owns the port | This app, reading and writing |
| Message direction | One per message: To PC or To micro |
| Sending | Only by user action, only when the link code allows it |
| Raw message split (raw log) | 50 ms silence gap, rows closed at 512 bytes |
| Idle / Timeout (raw log) | 1 s / 5 s |
| Test outcome | Passed when feedback arrives within `REPLY_TIMEOUT_S` |

**Open items for the project owner** (all inside `protocol.py`; the placeholder in 5.7 stands until decided):

1. Raw bytes or text characters on the wire.
2. The width, order and sign of Value.
3. The checksum algorithm and what it covers.
4. What the reserved header bits (6 to 8) and information bits (3 to 8) mean.
5. What BERP stands for (shown as "BERP" until told).
6. Whether the micro sends connection messages by itself or only when asked.
7. Whether a test passes only on feedback arriving, or also on the feedback value.
8. Whether a message may name several components in its header.
9. Whether the ESC/Motor needs a confirmation or a stop button before values are sent.
