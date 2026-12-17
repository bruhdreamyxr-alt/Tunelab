"""Provider URL handling, metadata, request headers and output naming."""

import json
import os
import re


_TIKTOK_URL_RE = re.compile(
    r'https?://(?:www\.|m\.|vm\.|vt\.)?tiktok\.com/'
    r'|https?://(?:www\.)?t\.tiktok\.com/'
)

# Instagram posts, reels, and stories
_INSTAGRAM_URL_RE = re.compile(
    r'https?://(?:www\.)?instagram\.com/'
    r'(?:p/|reel/|reels/|stories/|tv/)'
)

_BROWSER_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
               '(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36')


# Matches SoundCloud set/playlist URLs (e.g. /sets/...). These should not be
# bulk-downloaded directly; we resolve to a single track via YouTube instead.
_SOUNDCLOUD_SET_RE = re.compile(r'/sets/', re.IGNORECASE)


def _normalize_spotify_url(raw_input: str) -> str:
    """Resolve Spotify share-link variants into an open.spotify.com URL.

    Handles `spotify:track:...` URIs and `spotify.link` short links (which the
    mobile/desktop Share button produces) by following the redirect, so the rest
    of the pipeline can treat them like normal Spotify links.
    """
    import downloader as dl

    raw = (raw_input or '').strip()
    if not raw:
        return raw_input
    uri_match = re.match(r'^spotify:(track|album|playlist|artist|episode|show):([A-Za-z0-9]+)$', raw)
    if uri_match:
        return f"https://open.spotify.com/{uri_match.group(1)}/{uri_match.group(2)}"
    if re.search(r'https?://(?:www\.)?spotify\.link/[\w]+', raw.lower()):
        try:
            req = dl._url_request(raw, headers={"User-Agent": dl._BROWSER_UA})
            with dl._urlopen(req, timeout=15) as resp:
                raw = resp.geturl()
        except Exception:
            pass
    # Normalize embed URLs (/embed/track/...) to their canonical page.
    raw = re.sub(r'https?://(?:www\.)?(?:open\.)?spotify\.com/embed/', 'https://open.spotify.com/', raw, flags=re.IGNORECASE)
    return raw


def _spotify_embed_metadata(raw_input: str):
    """Extract (title, artist) from Spotify's public embed-page JSON.

    Works for tracks (uses the track title + first artist) and for albums /
    playlists (uses the FIRST track in the track list, so we search for an
    actual song rather than the whole collection). Returns None if the embed
    page can't be fetched/parsed. This avoids both the DRM wall (we never try
    to download the stream) and any login requirement.
    """
    import downloader as dl

    m = re.search(
        r'(?:www\.)?(?:open\.)?spotify\.com/(?:[\w-]+/)?(?:embed/)?'
        r'(track|album|playlist|artist|episode|show)/([A-Za-z0-9]+)',
        raw_input or '',
        re.IGNORECASE,
    )
    if not m:
        return None
    kind, spotify_id = m.group(1), m.group(2)
    try:
        req = dl._url_request(
            f"https://open.spotify.com/embed/{kind}/{spotify_id}",
            headers={"User-Agent": dl._BROWSER_UA},
        )
        with dl._urlopen(req, timeout=15) as resp:
            txt = resp.read(2000000).decode('utf-8', errors='replace')
        m2 = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', txt, re.DOTALL)
        if not m2:
            return None
        j = json.loads(m2.group(1))
        ent = j.get('props', {}).get('pageProps', {}).get('state', {}).get('data', {}).get('entity', {})
        if not isinstance(ent, dict):
            return None
        if ent.get('type') == 'track':
            title = ent.get('title') or ent.get('name') or ''
            artists = ent.get('artists') or []
            artist = artists[0].get('name', '') if artists and isinstance(artists[0], dict) else ''
            if title and artist:
                return title, artist
        # Albums / playlists: first track item has title + subtitle (artist).
        track_list = ent.get('trackList')
        if isinstance(track_list, list) and track_list and isinstance(track_list[0], dict):
            title = track_list[0].get('title') or ''
            artist = track_list[0].get('subtitle') or ''
            if title and artist:
                return title, artist
    except Exception:
        pass
    return None


def _apply_platform_headers(ydl_opts: dict, url: str) -> dict:
    """Patch downloader options for sites that block generic clients.

    TikTok's WAF rejects yt-dlp's default browser fingerprint (and rejects
    downloads unless `Referer` points at tiktok.com), so when the URL is a
    TikTok link we:
      1. swap the aria2 referer to tiktok.com, and
      2. pin an impersonation target (`chrome/120`) that TikTok accepts,
         which requires the optional `curl_cffi` dependency to be installed.

    Instagram requests carry the browser user agent, origin and referer.
    """
    import downloader as dl

    if dl._TIKTOK_URL_RE.search(url or ''):
        try:
            args = ydl_opts.get('external_downloader_args')
            if isinstance(args, list):
                ydl_opts['external_downloader_args'] = [
                    a.replace('--referer=https://www.youtube.com/', '--referer=https://www.tiktok.com/')
                    for a in args
                ]
        except Exception:
            pass
        if dl._mod_yt_dlp() is not None:
            try:
                from yt_dlp.networking.impersonate import ImpersonateTarget
                ydl_opts['impersonate'] = ImpersonateTarget('chrome', '120', 'macos', '14')
            except Exception:
                pass

    if dl._INSTAGRAM_URL_RE.search(url or ''):
        # Instagram requires proper browser headers and referer
        ydl_opts.setdefault('http_headers', {})
        ydl_opts['http_headers']['User-Agent'] = dl._BROWSER_UA
        ydl_opts['http_headers']['Referer'] = 'https://www.instagram.com/'
        ydl_opts['http_headers']['Origin'] = 'https://www.instagram.com'

    return ydl_opts


def media_output_template(download_folder, url: str) -> str:
    """Default yt-dlp output template for a media download.

    Captionless Instagram posts get the title "Video by <username>" from
    yt-dlp, so every post from one creator lands on the SAME filename --
    and because yt-dlp refuses to overwrite an existing finished video
    file by default, downloading a second post from the same account used
    to be silently skipped as "already downloaded" (see the 'overwrites'
    note in build_fast_yt_dlp_options). Including the post id (a unique
    shortcode for posts/reels) gives every download its own file. Other
    platforms carry unique ids inside their titles already and keep the
    clean name; the suffix also harmlessly rides along when an Instagram
    download falls back to a search on another site.
    """
    import downloader as dl

    if dl._INSTAGRAM_URL_RE.search(url or ''):
        return os.path.join(download_folder, '%(title)s [%(id)s].%(ext)s')
    return os.path.join(download_folder, '%(title)s.%(ext)s')
