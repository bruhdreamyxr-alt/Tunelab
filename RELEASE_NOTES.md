# TuneLab 3.0.0

TuneLab 3.0 brings downloads, your library and audio editing into one redesigned Windows desktop. You can now adjust a song while it plays, pick up a queue after restarting, and find or reconnect files without downloading them again.

**Installing on Windows?** Download `mysetup300.exe` under Assets. If you already use TuneLab, open **Updates** and check for updates. The `UniversalAudioStudio_3.0.0_update.zip` file is for the in-app updater.

## Download

- Paste one link per line, preview audio or video, and save your favorite format, quality and destination as a preset.
- See the queue, YouTube and SoundCloud discovery, and recent downloads on the same page. Choose a recent item to put its source link back in the input.
- Move a job to the front, retry failures or remove a waiting item. Each job remembers its settings across restarts. Cancel stops the transfer and leaves it queued for a fresh start.
- Turn off link inspection in Settings if you prefer to skip title and artwork requests when pasting links.

## Library

- Switch between list and artwork views, sort and filter media, organize favorites and collections, edit tags and play files.
- Use **Locate** to reconnect a moved file, **Remove from Library** to remove one entry, or **Clear missing** to clean up broken references. Removing an entry leaves the media file on disk.
- Right-click an audio file to open it in Studio. Reuse the original source link to download a different format.
- Large libraries reopen faster. TuneLab reuses unchanged rows, scans older download folders once per refresh and loads up to 100 recent completed items.

## Studio

- Trim on a waveform, try presets and undo edits. Control speed and pitch independently or turn on **Link speed and pitch** for record-style playback.
- Hear speed, pitch, reverb, gain and fade changes during playback without restarting the preview. Buffered playback and smoother transitions reduce skips when adjusting controls.
- Preview up to 20 seconds. Trim, EQ, normalization and reverse changes take effect on the next preview. Export renders the full selection to a new file.

## Converter

- Convert batches of audio, video, After Effects projects and presets. AEP and FFX targets cover After Effects 2020-2026.
- Compatibility warnings explain when project formats differ. The optional best-effort AEP mode changes version headers only. It cannot migrate incompatible features, and the result may not open in the target version.

## Desktop, settings and updates

- Six pages share a compact sidebar, consistent themes and a player. Customize the accent color, transfer settings and completion notifications, or export and import your settings.
- Press **Ctrl+K** for commands, **Ctrl+1** through **Ctrl+6** to switch pages, **Ctrl+L** for links, **Ctrl+F** for search and **Ctrl+Enter** to start a batch on Download.
- Manage app and downloader engine updates on the Updates page. Read release notes, skip a version or undo a skip. TuneLab blocks engine updates during active downloads.
- Update checks now use the renamed TuneLab GitHub repository.

## Reliability and upgrading

- Downloads use a separate temporary folder for each transfer and preserve existing files with the same name. Empty audio files and unrelated older songs no longer count as successful downloads.
- Cancelling a download stops retries and alternative searches. Queue completion and the new Library entry are saved together.
- The downloader is split into smaller modules. New regression tests cover audio playback, queue recovery, library performance, themes and navigation.
- The new Qt desktop replaces the classic interface. Older shortcuts open the new desktop. TuneLab reads existing preferences and imports previous history and pending jobs without deleting the original files.

[Full changes since 2.10.1](https://github.com/bruhdreamyxr-alt/Tunelab/compare/v2.10.1...v3.0.0)
