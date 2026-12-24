# Send with a code

Send files or folders of any size to somebody who is **not paired**: they scan a QR code, open a link or type a code, see
what it is, and download it straight from the sender's device. No account, no upload, no size limit of our own.

## What is there already, and what is new

| Needed | There | New |
|---|---|---|
| Direct, encrypted way between two networks | iroh, `remote.py`, `IrohNode.kt` | |
| Meeting by a code | laptop pairing (`Meeting`) | the same idea with its own ALPN, for a day instead of two minutes |
| Going on after a dropout | laptops, direct phones | also after SyncPad was closed on the receiving side |
| Somebody who is not paired | | the whole feature |

## How it works

1. The code is 10 characters (`ABCDE-FGHJK`, 50 random bits). Both sides turn it into a key with scrypt. The sender opens a
   **temporary** iroh endpoint with that key; the receiver dials its public id. Nobody can get from the id to the code, and
   nothing is stored on a server: the relay only helps the two to meet.
2. The receiver sees the sender's name, the files and the size, and taps **Download**. Nothing is saved before that.
3. It fetches the files, four at a time. After a dropout it asks from the byte it has.
4. The code ends when the one person has everything, when the time is up, when the sender stops it, or when SyncPad is closed.

## Safety

- The code opens these files and nothing else: another endpoint, another ALPN, only `hello`, `get`, `at`, `done`. No pairing, no
  control, no clipboard, no other files. The receiver names a number from the list, never a path.
- **Just one person** is the default: whoever starts the download first has it, others are told that it is taken.
- **How long**: 1 hour, 1 day (default), or until stopped. The sender sees who is there, and can stop at any time.
- The receiver cleans every name, keeps everything inside a folder of its own, never overwrites, checks the free space, and marks
  files as coming from the internet, so that Windows asks before a program is started.
- Links from chat apps are safe to preview: the code is after the `#`, which browsers never send to the website.

## Limits, said in the app

- Both devices must be on, with SyncPad open, until it is done.
- Without a direct path the free relays pass about 0.4 Mbit/s. Then both sides say so and show an honest time.
- Both need this version. Browser, iPhone and Mac: not in this step.

## Order

1. Protocol and laptop core (`sendcode.py`), tested with two real endpoints in one process
2. Laptop: a Files card, sheets for sending and getting
3. Phone: the same protocol in Kotlin (`send/`), page, foreground service, share sheet, scanner
4. Laptop to phone and back in one test, against the real laptop code
5. The website's `get` page, for links. It goes live with the next release, not before.

## Tests

Right and wrong codes, one person and many, time up, stopped, a file changed or deleted meanwhile, dropouts in the middle, going on after
a restart, thousands of small files, more than 4 GB, hostile names and sizes, a full disk.
