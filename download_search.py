"""Track search, metadata lookup, and result selection helpers."""

import html
import json
import re
import urllib.parse
from typing import Any, Optional

import downloader as _downloader


def _build_spotify_search_query(raw_input: str) -> Optional[str]:
    """Build a YouTube search query for a Spotify track/album/playlist link.

    Spotify streams are DRM-protected so they can't be downloaded directly --
    instead we extract the track title + artist and search YouTube for that
    track (the same strategy used for SoundCloud links). Covers track links,
    album/playlist links (uses the first track), `spotify:` URIs, embed links
    and `spotify.link` short links.
    """
    raw_input = _downloader._normalize_spotify_url(raw_input)

    # 1) Spotify embed-page JSON: precise title + artist for tracks and the
    #    FIRST track of albums/playlists. No DRM wall, no login, no rate limit.
    meta = _downloader._spotify_embed_metadata(raw_input)
    if meta:
        title, artist = meta
        canon = _downloader._canonical_metadata(artist, title)
        if canon:
            artist, title = canon['artist'], canon['title']
        return f"ytsearch1:{artist} {title} official audio"

    # 2) oEmbed: title-only (Spotify's oEmbed omits author_name). Still useful
    #    when the embed fetch is blocked, and a bare song-title search works.
    try:
        oembed_url = f"https://open.spotify.com/oembed?url={urllib.parse.quote(raw_input, safe=':/?&=') }"
        with _downloader._urlopen(oembed_url, timeout=15) as resp:
            data = json.loads(resp.read().decode('utf-8', errors='replace'))
        title = data.get('title', '')
        if title:
            canon = _downloader._canonical_metadata("", title)
            if canon:
                title = canon['title']
            return f"ytsearch1:{title} official audio"
    except Exception:
        pass

    # 3) Last resort: parse the page HTML for og: metadata (reliable for tracks).
    try:
        req = _downloader._url_request(raw_input, headers={"User-Agent": _downloader._BROWSER_UA})
        with _downloader._urlopen(req, timeout=15) as resp:
            page_text = resp.read(200000).decode('utf-8', errors='replace')

        title_match = re.search(r'<meta property="og:title" content="([^"]+)"', page_text)
        desc_match = re.search(r'<meta property="og:description" content="([^"]+)"', page_text)
        title = html.unescape(title_match.group(1)) if title_match else ''
        desc = html.unescape(desc_match.group(1)) if desc_match else ''

        if title and desc:
            title_text = title
            # og:description for tracks is usually "Artist · Song · Year".
            artist_text = desc.split('•')[0].strip() if '•' in desc else desc.split('·')[0].strip()
            artist_text = artist_text.replace('Artist', '').replace('Album', '').strip(' -–')
            if artist_text and title_text:
                canon = _downloader._canonical_metadata(artist_text, title_text)
                if canon:
                    artist_text, title_text = canon['artist'], canon['title']
                return f"ytsearch1:{artist_text} {title_text} official audio"
            if title_text:
                canon = _downloader._canonical_metadata("", title_text)
                if canon:
                    title_text = canon['title']
                return f"ytsearch1:{title_text} official audio"
        elif title:
            canon = _downloader._canonical_metadata("", title)
            if canon:
                title = canon['title']
            return f"ytsearch1:{title} official audio"
    except Exception:
        pass

    return None


def _strip_soundcloud_noise(text):
    """Remove SoundCloud page chrome from a title/artist string.

    Handles the common formats:
      "Track by Artist"
      "Stream Track by Artist | Listen online for free on SoundCloud"
      "Listen to Track by Artist #np on SoundCloud"

    The trailing "#np on SoundCloud" is spelled both ways in the wild - with and
    without the hash before SoundCloud - and the current pages use the version
    without it, so a pattern that demanded the hash simply never matched and the
    whole tail stayed on as part of the artist's name.
    Returns the cleaned string (or '' when empty).
    """
    if not text:
        return ''
    s = str(text).strip()
    s = s.split('|')[0].strip()                            # "... | Listen online ..."
    s = re.sub(r'^Stream\s+', '', s, flags=re.IGNORECASE)
    s = re.sub(r'^Listen to\s+', '', s, flags=re.IGNORECASE)
    s = re.sub(r'\s*#np\s+on\s+#?SoundCloud\.?.*$', '', s,
               flags=re.IGNORECASE).strip()
    s = re.sub(r'\s+', ' ', s).strip()
    return s


def _soundcloud_fallback_text(raw_input: str) -> str:
    """The artist + title a SoundCloud link names, as plain search words.

    Used by the generic "this link is protected, go and find it" path, which
    otherwise falls back to the URL slug: soundcloud.com/alexg232/mary becomes
    the query "alexg232 mary", and a handle is not an artist - YouTube knows
    nothing about it, so the search returns unrelated tracks. The page itself
    says "Mary by Alex G", which is exactly what we want to search for.

    Returns '' when there is nothing usable, so the caller keeps its own
    fallback.
    """
    if 'soundcloud.com' not in (raw_input or '').lower():
        return ''
    try:
        query = _downloader._build_soundcloud_search_query(raw_input)
    except Exception:
        return ''
    if not query:
        return ''
    text = re.sub(r'^ytsearch\d+:\s*', '', query).strip()
    text = re.sub(r'\s+official audio\s*$', '', text, flags=re.IGNORECASE)
    return text.strip()


def _build_soundcloud_search_query(raw_input: str) -> Optional[str]:
    """Extract track title/artist from a SoundCloud link and build a YouTube search query.

    This prevents yt-dlp from downloading an entire album/playlist when given a
    SoundCloud track URL. Instead, we search YouTube for the specific track.
    """
    try:
        _ytdlp_mod = _downloader._mod_yt_dlp()
        if _ytdlp_mod is not None:
            with _ytdlp_mod.YoutubeDL({'quiet': True, 'noplaylist': True}) as ydl_meta:
                info = ydl_meta.extract_info(raw_input, download=False)
                if isinstance(info, dict):
                    # If it's a playlist/album, take the first entry
                    entries = info.get('entries')
                    if entries:
                        try:
                            entry_list = entries if isinstance(entries, list) else list(entries)  # type: ignore[assignment]
                            first = entry_list[0] if entry_list else None
                            if isinstance(first, dict):
                                info = first
                        except (TypeError, IndexError):
                            pass
                    title = info.get('title', '')
                    artist = info.get('artist', info.get('uploader', info.get('creator', '')))
                    if title and artist:
                        # Use the canonical catalog spelling when available so the
                        # YouTube query targets the right recording, not a remix.
                        meta = _downloader._canonical_metadata(artist, title)
                        if meta:
                            artist, title = meta['artist'], meta['title']
                        return f"ytsearch1:{artist} {title} official audio"
    except _downloader.DownloadCancelled:
        raise
    except Exception:
        pass

    # Fallback: parse the SoundCloud page HTML for og:title / og:description.
    # SoundCloud's og tags carry a lot of chrome ("Listen to <T> by <A> #np
    # on #SoundCloud", "<title> | Listen online for free ..."), so we strip
    # that noise before extracting artist/title instead of trusting the raw
    # segments (which previously turned the whole description into the artist
    # and made YouTube search return a completely different track).
    try:
        req = _downloader._url_request(raw_input, headers={"User-Agent": "Mozilla/5.0"})
        with _downloader._urlopen(req, timeout=10) as resp:
            # Meta tags live in <head>, which is typically the first few KB.
            # Reading just 32KB (not the full page) is plenty and avoids
            # downloading ~250KB of page body we never use.
            page_text = resp.read(32000).decode('utf-8', errors='replace')

        title_match = re.search(r'<meta property="og:title" content="([^"]+)"', page_text)
        desc_match = re.search(r'<meta property="og:description" content="([^"]+)"', page_text)
        og_title = html.unescape(title_match.group(1)) if title_match else ''
        og_desc = html.unescape(desc_match.group(1)) if desc_match else ''
        title, artist = '', ''

        # 1) og:title is either the bare title ("Mary") or "Track by Artist".
        if og_title:
            cand = _downloader._strip_soundcloud_noise(og_title)
            if ' by ' in cand:
                _t, _a = (p.strip() for p in cand.rsplit(' by ', 1))
                title, artist = _t, _a
            else:
                title = cand

        # 2) og:description "Listen to <T> by <A> #np on #SoundCloud" is the
        #    reliable source of the artist when og:title is bare.
        if og_desc and not artist:
            m = re.match(
                r'^Listen to\s+(?P<t>.+?)\s+by\s+(?P<a>.+?)(?:\s*#np\s+on\s+#?SoundCloud.*)?$',
                og_desc, re.IGNORECASE | re.DOTALL,
            )
            if m:
                artist = _downloader._strip_soundcloud_noise(m.group('a'))
                if not title:
                    title = _downloader._strip_soundcloud_noise(m.group('t'))
            else:
                # Plain "Artist · Year" style description.
                artist = og_desc.split('•')[0].strip() if '•' in og_desc else og_desc.split('·')[0].strip()
                artist = artist.replace('Artist', '').replace('Album', '').strip(' -–')
                artist = _downloader._strip_soundcloud_noise(artist)

        # 3) page <title> "Stream <T> by <A> | Listen online for free on SoundCloud".
        if (not artist or not title) and page_text:
            pt = re.search(r'<title>(.*?)</title>', page_text, re.IGNORECASE | re.DOTALL)
            if pt:
                page_title = re.sub(r'\s+', ' ', pt.group(1)).strip()
                page_title = _downloader._strip_soundcloud_noise(page_title)
                if ' by ' in page_title:
                    p_t, p_a = (x.strip() for x in page_title.rsplit(' by ', 1))
                    if not title:
                        title = p_t
                    if not artist:
                        artist = p_a
                elif not title:
                    title = page_title

        if title and artist:
            meta = _downloader._canonical_metadata(artist, title)
            if meta:
                artist, title = meta['artist'], meta['title']
            return f"ytsearch1:{artist} {title} official audio"
        if title:
            meta = _downloader._canonical_metadata('', title)
            if meta:
                title = meta['title']
            return f"ytsearch1:{title} official audio"
    except Exception:
        pass

    # Last resort: build a query straight from the URL slug so a bare
    # /artist/track-title link still resolves to something searchable
    # instead of hard-erroring "could not extract metadata".
    try:
        parts = [p for p in urllib.parse.urlparse(raw_input).path.split('/') if p]
        if len(parts) >= 2:
            slug_artist = urllib.parse.unquote(parts[-2]).replace('-', ' ').strip()
            slug_title = urllib.parse.unquote(parts[-1]).replace('-', ' ').strip()
            if slug_title:
                meta = _downloader._canonical_metadata(slug_artist, slug_title)
                if meta:
                    slug_artist, slug_title = meta['artist'], meta['title']
                return f"ytsearch1:{slug_artist} {slug_title} official audio"
    except Exception:
        pass

    return None


def _score_yt_result(query_tokens: list, entry: dict, index: int) -> float:
    """Score how well a YouTube search result matches the user's query tokens.

    Higher is better. YouTube's own ordering is a strong prior, so we only move
    away from it when a later result clearly matches the query better or the top
    results are obvious non-original variants.
    """
    title = (entry.get('title') or '').lower()
    uploader = (entry.get('uploader') or entry.get('channel') or entry.get('creator') or '').lower()

    score = 0.0
    covered = 0
    for tok in query_tokens:
        if tok in title:
            score += 2.0
            covered += 1
        # An artist token appearing in the channel/uploader is a strong signal.
        if tok in uploader:
            score += 0.7

    # Reward how much of the query is covered by the title (avoids picking a
    # video that only matches one tiny word).
    if query_tokens:
        score += (covered / len(query_tokens)) * 1.5

    # Prefer the exact query phrase appearing in the title.
    clean = re.sub(r'\s+', ' ', title)
    if any(tok in clean for tok in query_tokens) and ' '.join(query_tokens[:3]) in clean:
        score += 1.0

    # Penalize obvious non-original variants -- but ONLY if the user did not
    # explicitly ask for that kind of video (e.g. "remix", "live").
    bad_words = ('cover', 'karaoke', 'instrumental', 'tribute', 'remix', 'slowed',
                 'reverb', 'nightcore', 'mashup', 'sped up', 'spedup', '10 hour',
                 '1 hour', 'hour loop', 'loop', 'official trailers', 'unplugged',
                 'acoustic', 'reaction', 'live session', '8d', 'lyrics', 'lyric',
                 'music video', 'visualizer', 'bass boosted', 'bassboosted',
                 'amped', 'slowed and reverb')
    for bad in bad_words:
        if bad in title and bad not in query_tokens:
            score -= 1.2
    if 'live' in title and 'live' not in query_tokens:
        score -= 0.8
    # Stronger penalty: these are fundamentally *different recordings* (a
    # session/alternate take), not just video variants -- so matching every
    # keyword should NOT let them beat the studio original.
    for alt in ('unplugged', 'acoustic', 'live session', 'mtv unplugged',
                'reaction', 'stripped', 'piano', 'pianoforte', 'orchestral'):
        if alt in title and alt not in query_tokens:
            score -= 3.0

    # Even the *clean* studio upload must beat lyric/visualizer/8D/remix-styled
    # re-uploads that happen to rank high. These format markers are never what
    # a music search wants when they aren't part of the query already.
    for fv in ('8d', 'lyrics', 'lyric', 'lyric video', 'music video',
               'visualizer', 'official video', 'official music video',
               'slowed and reverb', 'sped up', 'slowed', 'bass boosted'):
        if fv in title and fv not in query_tokens:
            score -= 2.0

    # More precise handling of processed/variant titles: "Alex G - Mary
    # (8D Audio)" contains every query word (alex/mary/audio) so it would
    # otherwise outrank the clean studio "Mary". Penalize extra title words the
    # query never asked for, and reward titles made of ONLY query words.
    title_words = [w for w in re.findall(r'\w+', title) if len(w) > 1]
    query_set = set(query_tokens)
    extra_words = [w for w in title_words if w not in query_set]
    if extra_words:
        score -= 0.8 * len(extra_words)
    if title_words and all(w in query_set for w in title_words):
        score += 0.8

    # Real songs usually run ~1.5-8 minutes; reward that range, penalize clips.
    duration = entry.get('duration') or 0
    if isinstance(duration, (int, float)):
        if 20 <= duration <= 480:
            score += 0.8
        elif duration and duration < 15:
            score -= 2.0

    # Prefer official uploads.
    if 'official' in title:
        score += 0.4
    if 'topic' in uploader:
        score += 0.6

    # Weak prior favoring YouTube's earlier (higher-ranked) results.
    score -= index * 0.6
    return score


_SEARCH_FILLER = {
    "official", "audio", "video", "lyric", "lyrics", "song", "full",
    "hd", "4k", "hq", "feat", "ft", "with",
}


_ITUNES_SEARCH_URL = "https://itunes.apple.com/search"


def _tokenize(text) -> set:
    """Return the set of lowercase word tokens (len>1) in *text*."""
    return {t.lower() for t in re.findall(r"\w+", text or "") if len(t) > 1}


def _overlap(a: set, b: set) -> float:
    """Fraction of *b*'s tokens that appear in *a*."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(b)


def _http_get_json(url: str, timeout: float = 8.0):
    """GET *url* and parse JSON, or return None on any failure."""
    try:
        req = _downloader._url_request(url, headers={"User-Agent": _downloader._BROWSER_UA})
        with _downloader._urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def _http_get_bytes(url: str, timeout: float = 8.0) -> Optional[bytes]:
    """GET *url* and return raw bytes, or None on any failure."""
    try:
        req = _downloader._url_request(url, headers={"User-Agent": _downloader._BROWSER_UA})
        with _downloader._urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception:
        return None


_VARIANT_TOKENS = {
    "cover", "covers", "karaoke", "instrumental", "tribute", "remix",
    "bootleg", "live", "acoustic", "unplugged", "orchestral", "orchestra",
    "piano", "pianoforte", "rework", "edit", "mix", "mashup", "nightcore",
    "slowed", "reverb", "sped", "spedup", "demo", "session", "reprise",
    "version", "vip", "extended", "minus", "radio", "looped", "8d",
}


def _canonical_metadata(artist: str, title: str) -> Optional[dict]:
    """Best-effort canonical artist/title/duration/artwork via the iTunes Search API.

    The iTunes catalog is a clean source of the *correct spelling* of an artist +
    track name, so using it before a YouTube search fixes real wrong-song
    failures. It is, though, a *catalogue*, not an oracle: it will happily answer
    "Alex G Mary" with a tribute album by someone else and "Mary" with a
    completely different record. Treating that answer as canonical is how a
    request for one song silently became another.

    So a result is only believed when it corroborates what we already know:

    * the artist has to match. A title is not an identity - "Mary", "Mary" and
      "Roygbiv" are each a hundred different recordings - so a title match on its
      own is never enough, and a lookup with no artist to compare against returns
      nothing at all rather than guessing.
    * the track name may not gain a mix/take the caller did not ask for
      ("Blinding Lights" must not come back as "Blinding Lights (Remix)").

    When a result passes both, the caller's own artist is kept and the catalogue
    contributes the spelling, album, artwork and duration. Returns None on any
    error/empty/rejected result so callers keep their existing fallback chain.
    """
    try:
        # No artist means nothing can corroborate a match: a title-only catalogue
        # lookup is a guess, and a wrong guess rewrites the song.
        if not _downloader._tokenize(artist) or not _downloader._tokenize(title):
            return None
        term = f"{artist} {title}".strip()
        url = ("{0}?media=music&entity=song&limit=8&term={1}".format(
            _ITUNES_SEARCH_URL, urllib.parse.quote(term)))
        data = _downloader._http_get_json(url, timeout=6.0)
        if not data or not data.get("results"):
            return None
        qart, qtit = _downloader._tokenize(artist), _downloader._tokenize(title)
        best, best_score = None, 0.5
        for r in data["results"]:
            rart = r.get("artistName") or ""
            rtit = r.get("trackName") or ""
            rart_toks, rtit_toks = _downloader._tokenize(rart), _downloader._tokenize(rtit)
            if not rart_toks and not rtit_toks:
                continue
            # The same recording means the same artist. Without this the search
            # happily returns a tribute album by a different act.
            if _downloader._overlap(rart_toks, qart) < 0.5:
                continue
            # ... the same mix ...
            if (rtit_toks - qtit) & _VARIANT_TOKENS:
                continue
            # ... and the same song. The artist alone is not enough: an artist
            # has a whole catalogue, and "Alex G / Mary (Piano Version)" would
            # otherwise match a completely different Alex G track that happens
            # to share one word.
            title_score = _downloader._overlap(rtit_toks, qtit)
            if title_score < 0.5:
                continue
            artist_score = _downloader._overlap(rart_toks, qart)
            score = 0.7 * title_score + 0.3 * artist_score
            if score > best_score:
                best_score = score
                best = r
        if not best:
            return None
        duration = None
        ms = best.get("trackTimeMillis")
        if isinstance(ms, (int, float)) and ms:
            duration = ms / 1000.0
        # iTunes artwork URL (replace '100x100' with '600x600' for high-res)
        artwork_url = best.get("artworkUrl100", "").replace("100x100", "600x600") if best.get("artworkUrl100") else ""
        return {
            # The caller's artist is the one the user linked to; a catalogue
            # credit string ("The Weeknd & ROSALA") makes a worse search query.
            "artist": artist.strip(),
            "title": (best.get("trackName") or title).strip(),
            "album": (best.get("collectionName") or "").strip(),
            "genre": (best.get("primaryGenreName") or "").strip(),
            "year": str(best.get("releaseDate", "")[:4]) if best.get("releaseDate") else "",
            "duration": duration,
            "artwork_url": artwork_url,
        }
    except Exception:
        return None


def _simplify_search(query_text: str) -> str:
    """Drop filler words so a follow-up search has more room to hit.

    e.g. 'Radiohead Karma Police official audio' -> 'Radiohead Karma Police'.
    """
    m = re.match(r"^ytsearch\d+:\s*(.*)$", query_text or "", re.IGNORECASE)
    text = m.group(1) if m else (query_text or "")
    tokens = [t for t in re.findall(r"\w+", text)
              if t.lower() not in _SEARCH_FILLER]
    return " ".join(tokens)


def _pick_best_entry(entries: list, query_tokens: list) -> Optional[dict]:
    """Pick the best-scoring YouTube search result, with a sanity gate.

    The existing scorer weights offsets toward "official / topic / earlier";
    we add one hard check on top: the chosen title must actually contain a
    meaningful fraction of the query tokens, otherwise it is a wrong match
    and we report "nothing found" so the caller can retry/fall back instead
    of silently downloading a completely different song.
    """
    best, best_score = None, float("-inf")
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        score = _downloader._score_yt_result(query_tokens, entry, i)
        if score > best_score:
            best_score = score
            best = entry
    if best is None:
        return None
    meaningful = [t for t in query_tokens if t not in _SEARCH_FILLER]
    if meaningful:
        title = (best.get("title") or "").lower()
        covered = sum(1 for t in meaningful if t in title)
        if covered / len(meaningful) < 0.5:
            return None
        # Last gate. When nothing in the query asked for a cover, an instrumental
        # or a remix, then a result set made up of *only* those is a different
        # recording rather than a worse spelling of this one - and scoring cannot
        # see that, because the penalties are relative: with a single candidate
        # the cover still wins by default. Better to say "no match" than to hand
        # over a different song.
        if not (set(meaningful) & _VARIANT_TOKENS):
            titles = [(e.get("title") or "") for e in entries
                      if isinstance(e, dict)]
            if titles and all(_downloader._tokenize(t) & _VARIANT_TOKENS
                              for t in titles):
                return None
    return best


def _prepare_search(query_text: str):
    """Normalize a query (or 'ytsearchN:...' spec) and produce the search term + tokens."""
    m = re.match(r'^ytsearch\d+:\s*(.*)$', query_text or '', re.IGNORECASE)
    if m:
        query_text = m.group(1).strip()
    query_text = (query_text or '').strip()
    # Append "official audio" so YouTube itself ranks the real track first --
    # but don't double it if the query already ends with it.
    if query_text and not re.search(r'\bofficial audio\b', query_text, re.IGNORECASE):
        search_term = f"{query_text} official audio".strip()
    else:
        search_term = query_text
    query_tokens = [t.lower() for t in re.findall(r'\w+', search_term) if len(t) > 1]
    return search_term, query_tokens


def _search_and_download_best(query_text: str, ydl_opts: dict,
                              status_callback=None) -> Optional[dict]:
    """Search for `query_text` and download the best match in ONE yt-dlp session.

    This is the fast path: it runs a `ytsearch5` extraction (so the accuracy
    scorer can pick the best result) and then downloads straight from the
    already-fetched entry via `process_ie_result` -- skipping the second
    network extraction that the old "resolve to URL, then download URL" flow
    performed.

    Improvement over the plain scorer: each candidate must actually contain a
    meaningful fraction of the query tokens (see _pick_best_entry). If the
    first search finds no trustworthy match, the query is retried once with
    filler words (official/audio/lyrics/...) removed so obscure or
    remix-suffixed tracks still resolve.

    Returns the chosen entry (so callers can report its title / use its known
    thumbnail without any extra lookups), or None on failure.
    """
    if _downloader._mod_yt_dlp() is None or not query_text:
        return None
    search_term, query_tokens = _downloader._prepare_search(query_text)
    if not query_tokens:
        return None
    # Second attempt drops filler words ("official audio", "lyrics", "feat."...).
    # NOTE: build tokens directly -- _prepare_search() would re-append
    # "official audio", recreating the identical query.
    simplified = _downloader._simplify_search(search_term)
    queries = [(search_term, query_tokens)]
    if simplified and simplified != search_term:
        simple_tokens = [t.lower() for t in re.findall(r"\w+", simplified) if len(t) > 1]
        if simple_tokens:
            queries.append((simplified, simple_tokens))

    with _downloader._build_youtube_dl(ydl_opts) as ydl:
        for s_term, s_tokens in queries:
            if _downloader.is_download_cancel_requested():
                raise _downloader.DownloadCancelled()
            try:
                # ytsearch3 (not 5): the SC-derived query is precise
                # (artist+title+"official audio"), so the right result is almost
                # always rank 1-2. Three candidates keep the scorer accurate while
                # cutting YouTube search response size/parse time.
                info = ydl.extract_info(f"ytsearch3:{s_term}", download=False)
            except _downloader.DownloadCancelled:
                raise
            except Exception:
                if _downloader.is_download_cancel_requested():
                    raise _downloader.DownloadCancelled()
                continue
            if _downloader.is_download_cancel_requested():
                raise _downloader.DownloadCancelled()
            if not isinstance(info, dict):
                continue
            entries = info.get('entries') or []
            best = _downloader._pick_best_entry(entries, s_tokens)
            if best is None:
                continue
            # Store canonical metadata from the chosen entry so the post-download
            # ID3 tag writer (ui._finalize_download) can tag the file with the
            # correct artist/title instead of the YouTube video title.
            try:
                best_title = best.get("title", "")
                best_artist = best.get("uploader", best.get("creator", best.get("channel", "")))
                if best_title:
                    _downloader.set_last_dl_metadata(artist=best_artist, title=best_title)
            except Exception:
                pass
            # ... and say which video that was. A search that quietly hands over
            # a different recording is invisible until the user plays the file and
            # notices, and the chosen title is the one fact that settles it.
            if status_callback is not None:
                try:
                    chosen = str(best.get("title") or "").strip()
                    if chosen:
                        status_callback(f"Found: {chosen}", "#3498db")
                except Exception:
                    pass
            # Download from the already-extracted info dict (no re-extraction).
            ydl.process_ie_result(best, download=True)
            return best
    return None


def search_tracks(query: str, limit: int = 3,
                  provider: str = "youtube") -> list[dict[str, Any]]:
    """Return YouTube or SoundCloud matches without downloading them."""
    query = str(query or "").strip()
    if len(query) < 2:
        return []
    limit = max(1, min(int(limit), 5))
    provider = str(provider or "youtube").strip().lower()
    if provider not in ("youtube", "soundcloud"):
        raise ValueError(f"Unsupported track search provider: {provider}")
    if _downloader._mod_yt_dlp() is None:
        raise RuntimeError("The yt-dlp Python module is not available.")

    with _downloader._build_youtube_dl({
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
        "noplaylist": True,
        "socket_timeout": 8,
    }) as ydl:
        prefix = "scsearch" if provider == "soundcloud" else "ytsearch"
        info = ydl.extract_info(f"{prefix}{limit}:{query}",
                                download=False)

    if not isinstance(info, dict):
        return []
    results = []
    for entry in info.get("entries") or []:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or "").strip()
        user = entry.get("user")
        user_name = user.get("username") if isinstance(user, dict) else ""
        video_id = str(entry.get("id") or "").strip()
        url = str(entry.get("webpage_url") or "").strip()
        if not url and video_id:
            url = f"https://www.youtube.com/watch?v={video_id}"
        if not title or not url.startswith(("http://", "https://")):
            continue
        results.append({
            "title": title,
            "url": url,
            "uploader": str(entry.get("uploader") or entry.get("channel")
                            or entry.get("artist") or user_name or ""),
            "duration": entry.get("duration"),
            "provider": provider,
        })
        if len(results) >= limit:
            break
    return results
