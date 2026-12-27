# Changelog

## 0.16.1, 27 December 2026

- Updates: SyncPad no longer says Could not reach GitHub when it can. GitHub allows 60 update checks an hour for each internet address, shared by all your devices and sometimes by your provider's other customers. The laptop and the phone now ask in a way that has no such limit
- Phone: an update that is interrupted goes on where it stopped, instead of failing at the first dropout
- If you have 0.16.0 or older and see Could not reach GitHub: wait up to an hour and check again, or download this version once from the website

## 0.16.0, 27 December 2026

- Permissions for each phone: on the laptop, open Phones and press Permissions. Choose Always, Ask me or Never for mouse and keyboard, seeing the screen and files, and switch the clipboard on or off. One phone can control the laptop while another cannot
- A phone you pair from now on asks first: the laptop shows a question with Always allow, Just this time and Don't allow. Phones you paired before keep what they could do until you change it
- A change works at once: held keys are let go, and the picture and file transfers end. The phone shows what it may not do, and can ask
- Your phone beside the Start menu: press the Windows key to see its notifications, newest photos and battery, answer messages, take or decline calls, let it ring, and send files
- The panel has the same glass as Start and moves with it. Notifications and photos are off until you turn them on, on the phone. Turn the panel off in Settings if you do not want it
- SyncPad Control, the add-on: some phones end it in the background, and Android then says Not working. It is no longer closed when you clear your recent apps, and both apps now say when it was stopped and how to keep it running
- A received file no longer fails when a virus scanner looks at it while it is being saved. The laptop's settings survive a power cut in the middle of saving
- Laptop to laptop: a long text or picture you paste arrives whole or not at all, never damaged. Turning off control, files or the internet ends what is running at once, and keys are let go after every pause of the line, not only the first
- Send with a code: removing an old entry with the same code no longer deletes files of the new transfer
- What was waiting for a phone you forget is no longer sent to another phone
- Phone to phone, phone to laptop and laptop to laptop were attacked on purpose before this release: lines that drop all the time, many devices at once, broken and hostile messages. More than 30 mostly small bugs are fixed
- Good to know: update the laptop and the phone, and the add-on too if you use it. The Start menu panel, the permissions and the add-on fix are new and were tested on a laptop with simulated phones, not yet on real ones
- Good to know: a phone in Bluetooth mode is a keyboard paired with Windows itself, so the permissions do not cover it

## 0.15.0, 25 December 2026

- SyncPad uses less battery, memory and processor time. Nothing was taken away
- Phone: the pad dims after a minute without a touch, and the phone may go to sleep after ten. The next touch brings a dimmed pad back and works as usual. It stays on while you watch the laptop's screen, point with Air or show slides
- Phone: Wi-Fi runs at full power only while you use SyncPad, animations come to an end, and a laptop that is away is searched for less often. A touch looks for it at once
- Prefer it as it was? On the phone, turn off Save battery while idle in Settings
- Laptop: with nothing going on, the open window uses about a quarter of the processor time it did, and a minimized one almost none
- Laptop: most of the memory the window used is given back soon after you close it. In our test 108 to 131 MB became 9 to 26 MB
- A phone that stays connected while SyncPad is closed is no longer woken for things it cannot show
- Good to know: the numbers were measured on one laptop. How much longer a phone's battery lasts has not been measured yet

## 0.14.0, 25 December 2026

- The phone stays connected to your laptop after you close SyncPad, so files and copied text still arrive. A quiet notification shows it, and Stop there ends it until you open SyncPad again
- It finds the laptop by itself after the phone or the laptop restarts, and when the laptop wakes up
- A notification says when a file was saved on the phone, or when text was sent to it on purpose, while SyncPad is closed
- Made to spare the battery: on the same Wi-Fi the phone sleeps until the laptop has something for it. Away from home it lets go two minutes after the screen turns off, and looks again when the screen turns on and about every 15 minutes
- On from the start. The switch is on the phone under More, Connection: Stay connected when closed
- To browse the phone's files or start showing its screen, SyncPad still has to be open there
- The website has its dot grid, its own pointer, the floating bar and the movement back
- Good to know: the phone and the laptop both need this version. It is new and not yet tested on many phones, and how much battery it takes has not been measured. Some phones close apps to save power; if yours keeps disconnecting, tap Allow it in the background under the switch

## 0.13.0, 24 December 2026

- Send with a code: files or whole folders of any size to anybody who has SyncPad, without pairing, an account or an upload. Choose the files and give the other person the code, the QR code or the link
- The other person sees what it is and who sends it first; nothing is saved before they press Download
- A code is for one person or for anyone, and works for an hour, a day or until you stop it
- A transfer with a code goes on where it stopped after a dropout or a restart, and every file is checked when it arrives
- On the laptop it is on the Files page; on the phone under More, Send with a code, and in the share menu
- Updating the laptop shows how far the download is and how fast, and can be cancelled. If the connection breaks, stalls or crawls, it goes on where it stopped, also after a restart of SyncPad
- Fixed: after some errors the laptop's update could stay on Downloading until SyncPad was restarted
- The Phone screen page on the laptop looks new: a real-looking phone beside the words, with the time and five wallpapers that change every 15 seconds. While you share, the phone moves to the middle as before
- The website has a new look, the same as the apps, and nearly everything on it can be tried
- Good to know: both sides need this version, and SyncPad has to stay open on both until it is done. Send with a code is new and not yet tested between two real devices on different networks. Where no direct connection is possible it goes through a free relay at about 0.4 Mbit a second, too slow for big files

## 0.12.0, 24 December 2026

- The phone app has a new look, the same as the window on the laptop: light, dark, or as Android has it
- More on the phone starts with a map of your devices: how each is connected, its delay and this phone's battery, with quick actions below
- Search on the phone finds pages, settings, your deck keys and things to do on the laptop
- Phone to phone without a laptop: one phone shows a code, the other scans it, and photos, files and copied text go straight between the two
- Two phones find each other on the same Wi-Fi or a hotspot, and over the internet when they are apart. Without any network they can connect by radio (Wi-Fi Direct)
- A transfer between two phones goes on where it stopped after a break, and a file is kept only if it arrived whole
- Phones that are paired directly and also know the same laptop use it by themselves when they cannot reach each other
- Stay reachable: receive from your other phones while SyncPad is closed. Off from the start, and it needs a little battery
- The Phone screen page on the laptop is much calmer: the phone is the page, with one small bar beside it. Take a picture of the phone's screen, or drop files on the phone to send them
- Good to know: direct phone to phone is new and not widely tested on real phones yet, above all the radio link. Both phones need this version. Android asks for nearby devices (location before Android 13) only for the radio link

## 0.11.0, 23 December 2026

- Through the internet, View and control answers much faster when the two networks allow no direct path: about 0.13 seconds instead of 0.75 in our test. SyncPad now picks the nearest relay itself, it used to end up on one far away
- Pictures no longer pile up on a slow relay: SyncPad sends only what the relay passes, so what you see is what is there now
- Fixed: while files or pictures filled the relay, the other laptop could stay on Looking for it
- Files and clipboard on a relay give way to the pointer and keys
- The viewing window says Internet (relay) when there is no direct path
- The Overview shows every phone and laptop side by side. Drop files or folders on the one they are for, and watch the progress, speed and time left there
- Send files and folders to a linked laptop from the window. Folders stay folders there, and reach a phone as a zip
- A transfer between laptops goes on where it stopped when the connection comes back within two minutes, has no time limit any more, and can be cancelled from both sides
- New popup on the laptop that is seen or controlled: always there with a Stop button, small after a few seconds, with softer motion. It costs nothing while nothing moves
- The popup now also tells when somebody starts or stops viewing or controlling, when a connection is lost or back, and why control ended, also with the SyncPad window closed
- The Overview can also be a map: this laptop in the middle, a line to each device with how it is connected, its delay and what is moving
- Battery, charging and delay of your phones and laptops at a glance
- Why is it not connecting? Press Why? beside a laptop or phone that is missing: SyncPad says what is wrong and what to try first
- Permissions for another laptop can end by themselves: for this session or for one hour
- Activity lists connections, files and who used this laptop. It stays on this laptop, with names and times only, and can be cleared
- Quick actions on the Overview, up to six of your choice
- Good to know: both laptops need this version, also for folders and for going on after a break. Transfers with a phone still start over after a break, and the free public relays pass only about 0.4 Mbit a second, so pictures are softer there and big files take long

## 0.10.0, 23 December 2026

- Clipboard history, on the laptop and on the phone: text, links and pictures you copied, with search, pins and one press to copy again. Linked laptops add to it too
- The history is forgotten when SyncPad closes, unless you turn on Keep after a restart. Pinned entries are saved encrypted, and what a password manager marks as secret is never kept. You can turn it off
- Hear the phone on the laptop while its screen is shown: press the speaker and allow it on the phone. Android calls this the microphone, but SyncPad never opens the microphone. Android 10 or newer
- Fixed: half of the phone screen on the laptop could turn black after a while
- Fixed: after one late picture the phone screen could shrink and grow again for a while, seen as stutter
- Phone to phone: send files and copied text from one phone to another through the laptop, which has to be on. The other phone is asked first, unless it chose to always accept
- Send to another phone is in the phone's share menu, and the laptop can pick the files too
- SyncPad now uses almost nothing while it waits in the tray: it sleeps until something happens
- With several phones connected, a file sent from the laptop goes to one phone, no longer to all of them
- Good to know: Phone to phone is not widely tested on two real phones yet, calls and some music and video apps do not share their sound, and the phone keeps playing too

## 0.9.0, 23 December 2026

- Your phone's screen live on the laptop, used with mouse and keyboard: tap, swipe, scroll, Back, Home and typing, over a cable, Wi-Fi or the internet
- Two ways to let the laptop control the phone: set it up over the USB cable, which feels best, or with the small add-on app SyncPad Control, which needs no cable. Ask the phone brings the question up there
- Start without asking, if you want it: Start on the laptop is enough, and sharing goes on after the phone locks. It needs the cable once, and on some phones a developer option
- The Laptops page now starts with two plain choices: Share mouse and keyboard, or View and control
- View and control: the other laptop's screen in a window or full screen, with a choice of display and quality, or only watch. The watched laptop shows who is connected and has a Stop button
- A cable between two laptops is used by itself, and Wi-Fi again when you unplug it: USB4 or Thunderbolt USB-C, network cables, USB-to-Ethernet adapters and some USB link cables. The app shows which cables work
- The laptop window can be resized and snapped, keeps its size, and no longer covers a hidden taskbar when maximised. Its search is better too
- Pairing laptops by code no longer leaves only one of them paired, waits for a stuck laptop nearby, or keeps showing a used code
- Forget ends control at once, and control of a laptop comes back by itself after a short dropout
- Good to know: laptop cables and View and control are not tested on many laptops yet, protected apps on the phone stay black, and the phone's sound is not sent

## 0.8.3, 22 December 2026

- Pair two laptops that are not on the same network: one shows a code, you type it on the other
- Laptops paired by code connect over the internet by themselves afterwards, with no address to type
- Choose what the other laptop may do right beside the code

## 0.8.2, 22 December 2026

- A phone that pairs again, also after a reinstall, replaces its old entry instead of showing twice (the phone needs this version too). Phones show when they were last used, and likely old pairings are pointed out
- Laptop Link: the mouse no longer stays captured when the other laptop refuses, is locked or drops out while you cross
- Ctrl+Alt+Esc also works on the laptop being controlled, and Ctrl+Alt+Del no longer leaves Ctrl and Alt stuck
- Selecting text or moving a window up to the edge no longer jumps to the other laptop
- Linked laptops find each other again after an address change, show Connected after unlocking, and keep their edges when a monitor is added, removed or resized
- Switching and Crossing wait show what you picked, Ask before receiving files works both ways, and questions wait for you if the window was closed
- Safer pairing codes between laptops: both laptops need this version to pair
- The phone no longer has to connect twice when a laptop link changes at the same moment

## 0.8.1, 22 December 2026

- The new laptop window opens again when a phone is paired; in 0.8.0 it never appeared
- SyncPad no longer stops with an error ("not a photo image") when it has to use the classic window

## 0.8.0, 22 December 2026

- Laptop Link: one laptop's touchpad, mouse and keyboard reach another, as if it were a second monitor. Push the pointer over the edge you set in the Laptops tab.
- Ctrl+Alt+Left and Right switch laptops, Scroll Lock comes back, and Ctrl+Alt+Esc always returns control at once.
- Pair two laptops by comparing a 6-digit code, or type the 8-character code the other laptop shows. Choose what each may do: control, clipboard, files (always, ask or never).
- Remote window: a paired laptop's screen in a window, controlled by clicking into it. Works from other networks too.
- Copy on one laptop and paste on the other, text, pictures and formatted text. Drag files across the edge into a folder or the Desktop.
- A new laptop window: the website's look, light and dark, with Overview, Phones, Laptops, Files, Phone screen and Settings, and Ctrl+K to reach anything. The classic window is still in Settings.
- The phone shows which laptops are linked and which one is in control.

## 0.7.1, 22 December 2026

- Zooming: the pointer stays on the picture, and a pinch no longer scrolls the laptop
- The Screen tab comes back at once, with the zoom as you left it
- A much sharper picture, above all on slow connections; Sharper picture is remembered
- Opening SyncPad on the laptop while it runs shows its window instead of a message

## 0.7.0, 19 December 2026

- The laptop's screen is now video from its graphics chip: about twice as smooth, and half the data.
- On a slow connection it stays quick and gets sharper when you stop, instead of falling behind.
- SyncPad starts faster, uses less power when idle, and Windows no longer slows it down in the background.

## 0.6.0, 19 December 2026

- The laptop's screen fills the phone when you hold it sideways, with the tools beside it, and has a full screen button upright too.
- Keyboard and extra keys on the Screen tab, without going back to the pad.

## 0.5.6, 19 December 2026

- Unlock works from the lock screen's clock picture, and never types into a permission prompt.
- A phone that connects while the laptop is locked gets the Unlock button.
- The lock-screen helper asks to be updated only when it changed.

## 0.5.5, 19 December 2026

- Typing works on the laptop's lock screen, and the phone's screen view shows it.

## 0.5.4, 18 December 2026

- Fixed: the lock-screen helper did not start while the laptop ran on battery.
- Updating the lock-screen helper waits for the old one to close.

## 0.5.3, 18 December 2026

- Fixed: the lock-screen helper could not start its typing part, so unlocking did nothing.
- The laptop app offers to update the lock-screen helper when it is from an older version.

## 0.5.2, 18 December 2026

- Both apps show their version and whether it is the newest, with Check now.
- Turning on lock screen and admin windows now says whether it worked.

## 0.5.1, 18 December 2026

- The phone app updates itself: tap Update and it downloads, checks and installs the new version, keeping your laptops and settings.
- The laptop app asks before updating, then restarts into the new version in the same folder.

## 0.5.0, 18 December 2026

- Unlock the laptop from the phone, with your fingerprint or screen lock. The PIN stays encrypted on the phone.
- An optional helper lets SyncPad work on the lock screen, in UAC prompts and in admin windows.
- The pad says when the laptop is locked.

## 0.4.0, 26 November 2026

- The laptop's screen over mobile data: a picture only when something changed, sized to what the network can carry.
- Pointer and keys go ahead of screen and file data across the internet.
- The Screen tab shows frames per second and the network's time per frame.
- The pairing code carries the laptop's internet address, so a phone can pair from anywhere.
- Internet speed test on the phone and the laptop.

## 0.3.1, 26 November 2026

- The website says who made it.
- On a laptop, an app named by version updates to the next version's name and keeps its shortcuts.
- The release workflow stays off until it is turned on, so it no longer reports failures.

## 0.3.0, 26 November 2026

- Connect from anywhere: on another Wi-Fi or mobile data, the phone reaches the laptop over the internet, direct when the networks allow.
- Update checks in both apps. Windows downloads, verifies and installs a new version when you click.
- The Windows window resizes, and shows everything on one screen when wide or maximised.
- Releases can be built and published by GitHub Actions from a tag.

## 0.2.1, 25 November 2026

- Both apps show their version in Settings.
- New website: smooth scrolling, its own pointer, a deck you can press, and a list of changes.
- One script now updates the version, downloads and checksums everywhere.

## 0.2.0, 25 November 2026

- First public release.
- Trackpad, keyboard, air mouse, slides, media, deck, gamepad, clipboard, files both ways and the laptop's screen.
- USB, Wi-Fi and Bluetooth, switchable from any page.
