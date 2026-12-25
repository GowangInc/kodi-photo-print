# Photo Print for Kodi

Use a TV remote to turn camera photos into postcards, bookmarks, filmstrips or mini prints. Preview the finished sheet, then confirm one copy. **Demo** works without a printer or memory card.

| Full photo | Bookmarks | Funreels |
| --- | --- | --- |
| [![Full postcard](screenshots/full-photo.png)](screenshots/full-photo.png) | [![Two long strips](screenshots/bookmarks.png)](screenshots/bookmarks.png) | [![Two three-frame filmstrips](screenshots/funreels.png)](screenshots/funreels.png) |
| **Split** | **Four photos** | **Eight minis** |
| [![Two half sheets](screenshots/split.png)](screenshots/split.png) | [![Two by two grid](screenshots/four-photos.png)](screenshots/four-photos.png) | [![Two by four grid](screenshots/eight-minis.png)](screenshots/eight-minis.png) |

## Try it

This is a Linux program add-on for Kodi with Python 3. The preview UI was exercised on Kodi 20.5 with Arctic: Zephyr – Reloaded. It uses that skin’s font names. The renderer runs in `/usr/bin/python3`, outside Kodi. Install Pillow 10.1 or later there. Printing also requires a local CUPS server and PyCUPS. On Ubuntu 24.04 the packages are `python3-pil`, `cups` and `python3-cups`.

1. From the repository root, build the add-on with `git archive --format=zip --output=script.camera.print.zip HEAD script.camera.print`. The GitHub source archive has a different folder structure and cannot be installed directly.
2. In Kodi, use **Add-ons → Install from zip file** and select `script.camera.print.zip`. Only install code you trust.
3. Open **Program add-ons → Photo Print → Demo**. Try **Layout** and choose a sheet. **Print (demo)** offers to save `demo-print.jpg` in the add-on profile; it never submits a print job.
4. To put it on Home, add the program to Favourites or point a custom skin shortcut at `RunAddon(script.camera.print)`.

## Pick and edit photos

Connect a camera in USB mass-storage mode or insert an SD card. The operating system must mount it under `/media/<user>/` or `/run/media/<user>/` for the Linux account running Kodi. The watcher waits for playback and dialogs to finish. Back dismisses it; use **Camera or SD card** to reopen it or to browse an already connected card. For PTP/MTP-only cameras, use a card reader.

- **Left / Right** changes photos. **Up / Down** moves between controls. **OK** selects. **Back** closes the preview.
- **Layout** starts with the selected picture repeated. The yellow frame marks the active panel on screen only. Press **OK** on **Slot**, move the frame with the arrows, then press **OK** to select or **Back** to cancel. Use **Left / Right** to replace the selected picture. Changing layouts keeps the slots that fit. Switching to Full photo keeps the selected picture.
- **Fill** crops to the frame. Choose **Move crop**, use the arrows and press **OK** to keep the change or **Back** to undo it. **Fit** shows the whole picture, adding white space if necessary. Rotate and Reset affect only the selected slot.
- Keep the card connected while editing. The add-on reads JPEG and PNG files up to 32 MiB, 36 megapixels and 16,000 pixels per side. It does not write to the card. Large collections may show a partial scan. Kodi and CUPS may retain cached or spooled data locally.

## Set up printing

Configure a local CUPS queue first. **Choose printer** lists direct USB queues and, if configured, one Canon SELPHY CP1500 network queue. The default paper is **100 × 148 mm postcard**, not 4 × 6 inches. The generic 4 × 6 inch option is for queues advertising that exact size. Check the printer driver’s output on one sheet before printing more.

For CP1500 Wi-Fi printing, the add-on expects the Linux `cups-browsed` driverless queue `Canon_SELPHY_CP1500` using `implicitclass://Canon_SELPHY_CP1500/`, the service name `Canon SELPHY CP1500`, and borderless postcard support. Install `cups-ipp-utils` for `ippfind`. On a trusted network, inspect your own printer locally:

```sh
lpstat -v Canon_SELPHY_CP1500
lpoptions -p Canon_SELPHY_CP1500 -l
ippfind -4 -T 3 _ipps._tcp --literal-name 'Canon SELPHY CP1500' --exec /usr/bin/printf '%s\t%s\n' '{}' '{txt_UUID}' \;
```

Enter the two values from the last command under **Photo Print → Configure → SELPHY IPPS address** and **SELPHY printer UUID**. Keep them private. The add-on requires one exact discovery match. This checks the advertised identity, not the authenticity of the network. When the queue is idle, have its administrator set `lpadmin -p Canon_SELPHY_CP1500 -o printer-error-policy=abort-job` to avoid automatic retries. Now select the printer in Photo Print.

**Print** sends the preview JPEG only after confirmation. A job number means CUPS accepted the job, not that paper came out. If submission is uncertain, the add-on blocks repeats. Check the printer and CUPS job history before clearing `submission.pending` in the add-on profile. Never retry blindly.

## Tests

Run `/usr/bin/python3 -B -m unittest -v test_camera` from the repository root. The tests drive the picker with simulated remote input and mock CUPS; the renderer and filesystem checks are real. The optional `/usr/bin/python3 -B validate_ipp.py` runs a synthetic job in a private Linux network namespace with `ippeveprinter`, D-Bus and Avahi. It requires unprivileged user namespaces and saves the emulator’s JPEG as `validated-postcard.jpg`. Neither test sends a job to a physical printer.
