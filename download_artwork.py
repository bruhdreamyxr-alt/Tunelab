"""Artwork discovery, image conversion, embedding, and audio tagging."""

import io
import os
from pathlib import Path
from typing import Any, Callable, Optional, cast

import downloader as _downloader


def _mp3_has_embedded_artwork(mp3_path: str) -> bool:
    if _downloader._mod_mutagen() is None:
        return False
    try:
        from mutagen.mp3 import MP3
        from mutagen.id3 import APIC

        audio = MP3(mp3_path)
        tags = audio.tags
        if tags is None:
            return False
        return any(isinstance(frame, APIC) for frame in tags.values())
    except Exception:
        return False


def _find_thumbnail_for_mp3(mp3_path: str) -> Optional[str]:
    base_path = os.path.splitext(mp3_path)[0]
    base_name = os.path.splitext(os.path.basename(mp3_path))[0]
    # 1) Exact sidecar files sharing the same base name as the MP3.
    #    (".image" is what yt-dlp names thumbnails whose format it can't infer --
    #    e.g. TikTok covers -- the real type is detected from magic bytes later.)
    for ext in ('.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif', '.image'):
        candidate = f"{base_path}{ext}"
        if os.path.exists(candidate):
            return candidate
    # 2) Any image in the same folder whose name starts with this MP3's name.
    #    yt-dlp writes e.g. "Song.webp" or "Song - [abc].webp".
    #    (We match by name instead of "newest file anywhere in the folder" so we
    #    never embed artwork belonging to a different track.)
    try:
        for p in Path(os.path.dirname(mp3_path)).glob(f"{base_name}*"):
            if p.is_file() and p.suffix.lower() in {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif', '.image'}:
                return str(p)
    except Exception:
        pass
    return None


def _normalize_image_bytes(raw: bytes):
    """Detect the real image format and return (mime, bytes) for embedding.

    Re-encodes anything that is not a plain JPEG/Png to a clean RGB JPEG using
    Pillow. This is essential for YouTube thumbnails, which are often `.webp`:
    writing webp bytes with an 'image/jpeg' MIME tag (the old behavior) produced
    a blank/invisible cover. Falls back to a best-effort read when Pillow is
    unavailable or the image is unreadable.
    """
    if not raw:
        return None, None

    fmt = None
    if raw[:8] == b'\x89PNG\r\n\x1a\n':
        fmt = 'PNG'
    elif raw[:2] == b'\xff\xd8':
        fmt = 'JPEG'
    elif raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        fmt = 'WEBP'
    elif raw[:6] in (b'GIF87a', b'GIF89a'):
        fmt = 'GIF'
    elif raw[:2] == b'BM':
        fmt = 'BMP'

    # Convert every non-JPEG format to JPEG for maximum player compatibility.
    _pil_image = _downloader._mod_image()
    if _pil_image is not None and fmt != 'JPEG':
        try:
            im = _pil_image.open(io.BytesIO(raw))
            im = im.convert('RGB')
            out = io.BytesIO()
            im.save(out, format='JPEG', quality=92)
            return 'image/jpeg', out.getvalue()
        except Exception:
            pass

    if fmt == 'PNG':
        return 'image/png', raw
    if fmt == 'WEBP':
        return 'image/jpeg', raw
    return 'image/jpeg', raw


def _normalize_image_file(image_path: str):
    """Convenience wrapper to normalize an image on disk into (mime, bytes)."""
    try:
        with open(image_path, 'rb') as f:
            raw = f.read()
    except Exception:
        return None, None
    return _downloader._normalize_image_bytes(raw)


def _embed_mp3_thumbnail(mp3_path: str, image_path: str) -> bool:
    if _downloader._mod_mutagen() is None:
        return False
    try:
        from mutagen.mp3 import MP3
        from mutagen.id3 import APIC, ID3
    except Exception:
        return False

    try:
        mime, image_data = _downloader._normalize_image_file(image_path)
        if not image_data:
            return False

        audio = MP3(mp3_path, ID3=ID3)
        if audio.tags is None:
            audio.add_tags()
        tags = audio.tags
        if tags is None:
            return False

        tags.delall('APIC')
        tags.add(
            APIC(
                encoding=3,
                mime=mime,
                type=3,
                desc='Cover',
                data=image_data,
            )
        )
        audio.save(v2_version=3)
        return True
    except Exception:
        return False


def _embed_artwork_bytes(mp3_path: str, image_bytes: bytes) -> bool:
    """Embed raw image bytes into an MP3, normalizing the format first."""
    if _downloader._mod_mutagen() is None or not image_bytes:
        return False
    try:
        from mutagen.mp3 import MP3
        from mutagen.id3 import APIC, ID3
    except Exception:
        return False
    try:
        mime, data = _downloader._normalize_image_bytes(image_bytes)
        if not data:
            return False
        audio = MP3(mp3_path, ID3=ID3)
        if audio.tags is None:
            audio.add_tags()
        tags = audio.tags
        if tags is None:
            return False
        tags.delall('APIC')
        tags.add(APIC(encoding=3, mime=mime, type=3, desc='Cover', data=data))
        audio.save(v2_version=3)
        return True
    except Exception:
        return False


def _fetch_thumbnail_bytes(thumbnail_url: str) -> Optional[bytes]:
    """Download a thumbnail URL into raw bytes (browser UA, small read)."""
    if not thumbnail_url:
        return None
    try:
        req = _downloader._url_request(
            thumbnail_url, headers={"User-Agent": "Mozilla/5.0"})
        with _downloader._urlopen(req, timeout=15) as resp:
            return resp.read()
    except Exception:
        return None


def _get_source_thumbnail_url(source_ref: Optional[str]) -> Optional[str]:
    """Best-effort extract the source media's thumbnail URL via yt-dlp.

    Works for a direct video link as well as a `ytsearchN:...` spec (in which
    case the first result's thumbnail is returned).
    """
    _ytdlp_mod = _downloader._mod_yt_dlp()
    if _ytdlp_mod is None or not source_ref:
        return None
    try:
        with _ytdlp_mod.YoutubeDL(cast(Any, {'quiet': True, 'noplaylist': True, 'skip_download': True})) as ydl:
            info = ydl.extract_info(source_ref, download=False)
            if not isinstance(info, dict):
                return None
            entries = info.get('entries')
            if entries:
                first = entries[0] if isinstance(entries, list) else None
                if not isinstance(first, dict):
                    return None
                info = first
            return info.get('thumbnail')
    except Exception:
        return None


def _embed_thumbnail_if_missing(
    mp3_path: str,
    status_callback: Callable[[str, str], Any],
    detail_callback: Optional[Callable[[str, str], Any]] = None,
) -> bool:
    if _downloader._mp3_has_embedded_artwork(mp3_path):
        return True

    image_path = _downloader._find_thumbnail_for_mp3(mp3_path)
    if image_path is None:
        return False

    if not _downloader._embed_mp3_thumbnail(mp3_path, image_path):
        return False

    try:
        os.remove(image_path)
    except Exception:
        pass

    callback = detail_callback or status_callback
    callback(f"Artwork embedded successfully into {os.path.basename(mp3_path)}.", "#2ecc71")
    return True


def _embed_artwork_lossless(filepath, ext, status_callback, detail_callback,
                              source_ref=None, thumbnail_url=None):
    """Embed cover art into FLAC/Opus/Ogg using mutagen's native handlers."""
    callback = detail_callback or status_callback
    if _downloader._mod_mutagen() is None:
        callback(f"Saved as {ext.lstrip('.').upper()} (mutagen not available for artwork).", "#f39c12")
        return

    # Try to find the thumbnail file that yt-dlp downloaded
    thumb_path = _downloader._find_thumbnail_for_mp3(filepath)
    image_data = None
    if thumb_path and os.path.exists(thumb_path):
        with open(thumb_path, 'rb') as f:
            image_data = f.read()
    elif thumbnail_url or source_ref:
        callback("Fetching artwork from source...", "#f39c12")
        url = thumbnail_url or _downloader._get_source_thumbnail_url(source_ref)
        if url:
            image_data = _downloader._fetch_thumbnail_bytes(url)

    if not image_data:
        callback(f"Saved as {ext.lstrip('.').upper()} (no thumbnail available).", "#f39c12")
        return

    mime, data = _downloader._normalize_image_bytes(image_data)
    if not data:
        callback(f"Saved as {ext.lstrip('.').upper()} (could not process artwork).", "#f39c12")
        return

    try:
        if ext in ('.flac',):
            from mutagen.flac import FLAC, Picture
            audio = FLAC(filepath)
            audio.clear_pictures()
            pic = Picture()
            pic.type = 3  # Front cover
            pic.mime = mime
            pic.desc = 'Cover'
            pic.data = data
            audio.add_picture(pic)
            audio.save()
        elif ext in ('.opus', '.ogg'):
            from mutagen.oggopus import OggOpus
            from mutagen.flac import Picture
            import base64
            audio = OggOpus(filepath)
            pic = Picture()
            pic.type = 3
            pic.mime = mime
            pic.desc = 'Cover'
            pic.data = data
            audio["metadata_block_picture"] = [base64.b64encode(pic.write()).decode("ascii")]
            audio.save()
        else:
            callback(f"Saved as {ext.lstrip('.').upper()} (format not supported for embedding).", "#f39c12")
            return

        callback(f"Artwork embedded into {os.path.basename(filepath)}.", "#2ecc71")

        # Clean up the thumbnail file if it exists
        if thumb_path and os.path.exists(thumb_path):
            try:
                os.remove(thumb_path)
            except Exception:
                pass
    except Exception as e:
        _downloader.logger.warning("Lossless artwork embed failed: %s", e)
        callback(f"Saved as {ext.lstrip('.').upper()} (artwork embed failed: {e}).", "#f39c12")


def _save_sidecar_artwork(filepath, status_callback, detail_callback,
                           source_ref=None, thumbnail_url=None):
    """For WAV/AIFF: save the cover art as a sidecar JPEG next to the audio."""
    callback = detail_callback or status_callback
    base = os.path.splitext(filepath)[0]
    sidecar = base + ".jpg"

    thumb_path = _downloader._find_thumbnail_for_mp3(filepath)
    if thumb_path and os.path.exists(thumb_path):
        try:
            import shutil
            shutil.copy2(thumb_path, sidecar)
            callback(f"Saved as WAV. Cover art saved as {os.path.basename(sidecar)}.", "#2ecc71")
            try:
                os.remove(thumb_path)
            except Exception:
                pass
            return
        except Exception:
            pass

    # Try fetching from URL
    url = thumbnail_url or _downloader._get_source_thumbnail_url(source_ref)
    if url:
        raw = _downloader._fetch_thumbnail_bytes(url)
        if raw:
            mime, data = _downloader._normalize_image_bytes(raw)
            if data:
                with open(sidecar, 'wb') as f:
                    f.write(data)
                callback(f"Saved as WAV. Cover art saved as {os.path.basename(sidecar)}.", "#2ecc71")
                return

    callback("Saved as WAV (no cover art available).", "#f39c12")


def _report_mp3_artwork_status(
    download_folder: str,
    status_callback: Callable[[str, str], Any],
    detail_callback: Optional[Callable[[str, str], Any]] = None,
    source_ref: Optional[str] = None,
    thumbnail_url: Optional[str] = None,
    before_files: Optional[set] = None,
    audio_path: Optional[str] = None,
) -> None:
    mp3_path = audio_path or _downloader._find_latest_mp3(download_folder, before_files=before_files)
    if mp3_path is None:
        callback = detail_callback or status_callback
        callback("Finished, but no audio file was found for artwork verification.", "#f39c12")
        return

    ext = os.path.splitext(mp3_path)[1].lower()
    if ext in ('.flac', '.opus', '.ogg'):
        _downloader._embed_artwork_lossless(mp3_path, ext, status_callback, detail_callback,
                                 source_ref, thumbnail_url)
        return
    elif ext in ('.wav', '.aiff'):
        _downloader._save_sidecar_artwork(mp3_path, status_callback, detail_callback,
                               source_ref, thumbnail_url)
        return

    if _downloader._embed_thumbnail_if_missing(mp3_path, status_callback, detail_callback):
        return

    # If no local thumbnail was produced (e.g. yt-dlp deleted it or couldn't
    # embed it), fetch the artwork directly from the source media's metadata.
    # Prefer a known thumbnail URL when the search already fetched one -- that
    # avoids yet another yt-dlp extraction just to look up the cover.
    if not _downloader._mp3_has_embedded_artwork(mp3_path):
        if thumbnail_url or source_ref:
            callback = detail_callback or status_callback
            callback("Fetching artwork from source metadata...", "#f39c12")
            thumb_url = thumbnail_url or _downloader._get_source_thumbnail_url(source_ref)
            raw = _downloader._fetch_thumbnail_bytes(thumb_url) if thumb_url else None
            if raw and _downloader._embed_artwork_bytes(mp3_path, raw):
                callback = detail_callback or status_callback
                callback(f"Artwork embedded successfully into {os.path.basename(mp3_path)}.", "#2ecc71")
                return

    if _downloader._mp3_has_embedded_artwork(mp3_path):
        callback = detail_callback or status_callback
        callback(f"Artwork embedded successfully into {os.path.basename(mp3_path)}.", "#2ecc71")
    else:
        callback = detail_callback or status_callback
        callback(
            "Download finished but no artwork was embedded. The source may not provide a thumbnail.",
            "#e74c3c",
        )


def _download_artwork_to_cache(artwork_url: str) -> str:
    """Download artwork image to a writable per-user cache folder.

    The cache deliberately does NOT live next to the executable: the packaged
    app installs under ``C:\\Program Files``, which standard users cannot write
    to, so folder creation there failed and artwork caching silently gave up
    (no embedded covers). A per-user cache is always writable.
    """
    if not artwork_url:
        return ""
    try:
        data = _downloader._http_get_bytes(artwork_url, timeout=10.0)
        if not data:
            return ""
        # Save to a per-user cache folder
        cache_dir = os.path.join(_downloader._get_user_data_dir(), ".artwork_cache")
        os.makedirs(cache_dir, exist_ok=True)
        # Use a hash of the URL as filename to avoid re-downloading
        import hashlib
        url_hash = hashlib.md5(artwork_url.encode()).hexdigest()[:12]
        ext = ".jpg" if artwork_url.lower().endswith((".jpg", ".jpeg")) else ".png"
        cache_path = os.path.join(cache_dir, f"artwork_{url_hash}{ext}")
        if not os.path.exists(cache_path):
            with open(cache_path, "wb") as f:
                f.write(data)
        return cache_path
    except Exception:
        return ""


def write_id3_tags(filepath: str, artist: str = "", title: str = "", album: str = "",
                    genre: str = "", year: str = "", artwork_path: str = "") -> bool:
    """Write proper ID3 tags to an MP3/FLAC so Windows file details show artist/title.

    Uses mutagen. Safe to call with empty metadata (returns False). Also embeds
    album artwork from artwork_path (or a sidecar thumbnail next to the file).
    """
    if _downloader._mod_mutagen() is None:
        return False
    if not filepath or not os.path.exists(filepath):
        return False
    if not artist and not title:
        return False

    ext = os.path.splitext(filepath)[1].lower()

    # Resolve artwork: explicit path → sidecar thumbnail → None
    resolved_artwork = artwork_path
    if not resolved_artwork or not os.path.exists(resolved_artwork):
        art_dir = os.path.dirname(filepath)
        base = os.path.splitext(os.path.basename(filepath))[0]
        for art_name in (base + ".jpg", base + ".png", base + ".jpeg",
                         "cover.jpg", "cover.png", "thumbnail.jpg", "thumbnail.png"):
            candidate = os.path.join(art_dir, art_name)
            if os.path.exists(candidate):
                resolved_artwork = candidate
                break

    try:
        if ext == ".mp3":
            from mutagen.mp3 import MP3
            from mutagen.id3 import TIT2, TPE1, TALB, TCON, TDRC, APIC
            try:
                audio = MP3(filepath)
            except Exception:
                return False
            if audio.tags is None:
                audio.add_tags()
            tags = audio.tags
            if tags is None:
                return False
            if title:
                tags["TIT2"] = TIT2(encoding=3, text=title)
            if artist:
                tags["TPE1"] = TPE1(encoding=3, text=artist)
            if album:
                tags["TALB"] = TALB(encoding=3, text=album)
            if genre:
                tags["TCON"] = TCON(encoding=3, text=genre)
            if year:
                tags["TDRC"] = TDRC(encoding=3, text=str(year))
            if resolved_artwork and os.path.exists(resolved_artwork):
                try:
                    with open(resolved_artwork, "rb") as art_f:
                        art_data = art_f.read()
                    # Match the MIME to the actual image so players render the
                    # cover (hardcoding image/jpeg made PNG album art blank).
                    art_lower = str(resolved_artwork).lower()
                    if art_lower.endswith(".png"):
                        _art_mime = "image/png"
                    elif art_lower.endswith((".webp", ".gif")):
                        _art_mime = "image/webp" if art_lower.endswith(".webp") else "image/gif"
                    else:
                        _art_mime = "image/jpeg"
                    tags["APIC"] = APIC(encoding=3, mime=_art_mime, type=3, desc="Cover", data=art_data)
                except Exception:
                    pass
            audio.save()
            return True

        elif ext == ".flac":
            from mutagen.flac import FLAC, Picture
            try:
                audio = FLAC(filepath)
            except Exception:
                return False
            if title:
                audio["title"] = title
            if artist:
                audio["artist"] = artist
            if album:
                audio["album"] = album
            if genre:
                audio["genre"] = genre
            if year:
                audio["date"] = str(year)
            # Embed album artwork
            if artwork_path and os.path.exists(artwork_path):
                try:
                    with open(artwork_path, "rb") as f:
                        art_data = f.read()
                    pic = Picture()
                    pic.data = art_data
                    pic.type = 3
                    pic.desc = "Cover"
                    pic.mime = "image/jpeg" if artwork_path.lower().endswith((".jpg", ".jpeg")) else "image/png"
                    audio.add_picture(pic)
                except Exception:
                    pass
            audio.save()
            return True

        else:
            return False
    except Exception as e:
        _downloader.logger.debug("write_id3_tags failed for %s: %s", filepath, e)
        return False
