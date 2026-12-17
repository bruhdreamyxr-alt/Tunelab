"""yt-dlp settings for the Python API and bundled command-line fallback."""

from typing import Any, Callable, Optional


def build_fast_yt_dlp_options(base_dir, output_template, audio_only: bool = False, perf_cfg: Optional[dict] = None, format_override: Optional[str] = None, player_client: Optional[list] = None) -> dict[str, Any]:
    # Merge perf config first so the video resolution cap (and everything else)
    # respects both the saved prefs and any caller-provided overrides.
    import downloader as dl

    cfg = dl.performance_config.copy()
    if isinstance(perf_cfg, dict):
        cfg.update(perf_cfg)
    # yt-dlp options are a loose dict; type-checkers often treat values as Unknown.
    # For video, cap the resolution if the user picked one — saves time, disk
    # and bandwidth when 4K isn't needed (the cap is applied at download time;
    # nothing is resized afterwards).
    if audio_only:
        base_format = 'bestaudio/best'
    else:
        base_format = dl.video_format_string(str(cfg.get('max_video_resolution', 'Best (up to 4K)')))
    # File names come from media_output_template (a unique post id, so two
    # downloads of the same title cannot collide). There is no user-supplied
    # override: an output template typed into the settings was read as a way to
    # change a track's artist/title, which it never was - it only renames the
    # file on disk. Tags are edited in one place, from the Downloader page.
    ydl_opts: dict[str, Any] = {
        'format': base_format,
        'outtmpl': output_template,
        'ffmpeg_location': dl.get_ffmpeg_location(),
        'quiet': True,
        'no_warnings': True,
        'noplaylist': True,
        'retries': 5,
        'fragment_retries': 10,
        # Back off BETWEEN RETRIES ONLY. Do NOT use sleep_interval/sleep_requests
        # for this: those are unconditional -- sleep_interval sleeps before
        # *every* download (even a first-try success) and sleep_requests sleeps
        # between every extraction request, so they tax the happy path to
        # protect a failure that usually never happens.
        # retry_sleep only fires when a request actually fails, which is the
        # 429 case that motivated it: re-firing a rate-limited request
        # immediately just deepens the limit.
        #   exp=1:20 -> 1,2,4,8,16,20,20... seconds, capped at 20
        'retry_sleep': {'http': 'exp=1:20', 'fragment': 'exp=1:20', 'extractor': 'exp=1:20'},
        'continue': True,  # resume interrupted .part downloads (aria2 also gets -c below)
        # An explicit download action must always produce the file. yt-dlp's
        # default never replaces an existing *finished* media file: it prints
        # "has already been downloaded" and returns SUCCESS without fetching
        # anything, so the UI reported "Finished" for a download that never
        # happened (typical trigger: a second captionless Instagram post from
        # the same account titles identically to the first one - also fixed
        # per-post by media_output_template). The flag only gates that
        # already-complete check: interrupted .part downloads still resume,
        # and the previous file survives until the new one is finalised
        # (downloads complete via .part then atomic replace), so a failed
        # attempt cannot destroy the old copy.
        'overwrites': True,
        'skip_unavailable_fragments': False,  # False = retry failed fragments instead of silently dropping them (dropping causes pixelated/blocky frames)
        'socket_timeout': 20,
        'concurrent_fragment_downloads': 8,
        'http_chunk_size': 1 << 20,
        'hls_prefer_native': True,
        'prefer_ffmpeg': True,
        'extractor_retries': 5,
        'geo_bypass': True,
        'geo_bypass_country': 'US',
        'force_ipv4': True,
        'user_agent': dl._BROWSER_UA,
        'http_headers': {
            'User-Agent': dl._BROWSER_UA,
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-us,en;q=0.5',
            'Accept-Encoding': 'gzip, deflate',
            'Connection': 'keep-alive',
            'Sec-Fetch-Mode': 'navigate',
            'Sec-Fetch-Site': 'none',
            'Sec-Fetch-Dest': 'document',
        },
        # NOTE: Do NOT pin youtube:player_client. Hardcoding legacy clients
        # ('android','ios','tv','web_embedded') caps YouTube formats far below
        # maximum (observed ~360p); letting yt-dlp use its defaults exposes
        # VP9/AV1 up to 4K+. Callers may still pass an explicit override
        # (e.g. the 403-retry paths) and that is honoured below.
    }


    # Apply tuned concurrency settings
    try:
        ydl_opts['concurrent_fragment_downloads'] = dl._clamp_fragment_downloads(
            cfg.get('concurrent_fragment_downloads',
                    ydl_opts['concurrent_fragment_downloads']))
        ydl_opts['http_chunk_size'] = int(cfg.get('http_chunk_size', ydl_opts['http_chunk_size']))
    except Exception:
        pass

    # External downloader (aria2) optional override
    if cfg.get('use_aria2'):
        aria2c = dl.get_fast_downloader_path()
        if aria2c:
            conn = dl._clamp_aria2_connections(cfg.get('aria2_connections', 16))
            args = ['-c', '-x', str(conn), '-s', str(conn), '-k', '1M', f'--user-agent={dl._BROWSER_UA}', '--referer=https://www.youtube.com/']
            ydl_opts.update({
                'external_downloader': 'aria2c',
                'external_downloader_args': args,
            })

    if format_override is not None:
        ydl_opts['format'] = format_override
    if player_client:
        # Explicit caller-provided client list (retry paths); empty/None = defaults.
        ydl_opts['extractor_args'] = {'youtube': {'player_client': list(player_client)}}
    if not audio_only:
        ydl_opts['merge_output_format'] = 'mp4'
        ydl_opts['remux_video'] = 'mp4'
        ydl_opts['writethumbnail'] = False
        ydl_opts['embedthumbnail'] = False
        ydl_opts['writeinfojson'] = False
        ydl_opts['writesubtitles'] = False
        # Pick codecs everything plays and imports directly — AV1 (av01),
        # 10-bit HEVC/H.264 and Opus audio are common yt-dlp picks that VLC
        # plays but After Effects rejects — and with no conversion step
        # afterwards, codec must outrank resolution (see
        # VIDEO_FORMAT_SORT_FIELDS): the file is final the moment it lands.
        ydl_opts['format_sort'] = list(dl.VIDEO_FORMAT_SORT_FIELDS)

    if audio_only:
        fmt = dl.AUDIO_FORMATS.get(dl._CURRENT_AUDIO_FORMAT, dl.AUDIO_FORMATS['mp3_vbr'])
        pp: dict[str, Any] = {
            'key': 'FFmpegExtractAudio',
            'preferredcodec': fmt['codec'],
        }
        if fmt['quality'] is not None:
            pp['preferredquality'] = fmt['quality']
        ydl_opts['postprocessors'] = [pp]
        ydl_opts['addmetadata'] = True
        ydl_opts['writethumbnail'] = True
        # Cover-art embedding is unreliable/impossible on raw WAV.
        ydl_opts['embedthumbnail'] = fmt['codec'] != 'wav'

    return ydl_opts


def _fallback_download_with_ytdlp_exe(
    input_query: str,
    output_template: str,
    audio_only: bool,
    status_callback: Callable[[str, str], Any],
    perf_cfg: Optional[dict] = None,
    format_override: Optional[str] = None,
    referer: str = 'https://www.youtube.com/',
) -> None:
    """Fallback download when yt_dlp module isn't available."""
    import downloader as dl

    cfg = dl.performance_config.copy()
    if isinstance(perf_cfg, dict):
        cfg.update(perf_cfg)

    # --force-overwrites mirrors overwrites=True from build_fast_yt_dlp_options:
    # the packaged EXE must never "succeed" by pointing at a same-named file
    # it did not download.
    cmd = [
        '--no-playlist',
        '--continue',
        '--force-overwrites',
        '--retries', '5',
        '--fragment-retries', '10',
        # Retry-only backoff; see build_fast_yt_dlp_options for why
        # --sleep-interval/--sleep-requests are the wrong (and much slower) tool.
        '--retry-sleep', 'http:exp=1:20',
        '--retry-sleep', 'fragment:exp=1:20',
        '--retry-sleep', 'extractor:exp=1:20',
        '--socket-timeout', '20',
        '--hls-prefer-native',
        '--extractor-retries', '5',
        '--no-warnings',
        '--quiet',
        '--ignore-errors',
        '--geo-bypass',
        '--geo-bypass-country', 'US',
        '--force-ipv4',
        '--user-agent', dl._BROWSER_UA,
        # NOTE: no --extractor-args player_client override here either; see
        # build_fast_yt_dlp_options - pinned legacy clients cap YouTube quality.
        '--referer', referer,
        '-o', output_template,
    ]

    if cfg.get('use_aria2'):
        aria2c = dl.get_fast_downloader_path()
        if aria2c:
            conn = dl._clamp_aria2_connections(cfg.get('aria2_connections', 16))
            # NOTE: never embed a space-containing value in this string. yt-dlp
            # splits --external-downloader-args on whitespace before invoking
            # aria2c, so a user-agent like
            #     Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/...
            # was chopped into separate tokens and aria2c treated "(Windows" as
            # a URI, aborting every download with:
            #   [download_helper.cc:451] errorCode=1
            #   Unrecognized URI or unsupported protocol: (Windows
            #   ERROR: aria2c exited with code 1
            # The Python API path passes these as a *list* so each element stays
            # one argv entry and it was unaffected -- which is why this only ever
            # broke the yt-dlp.exe fallback used by the packaged EXE.
            # yt-dlp already forwards its own --user-agent/--referer to aria2c as
            # --header arguments (see Aria2cFD._make_cmd), so repeating them here
            # is unnecessary as well as harmful.
            cmd += ['--external-downloader', 'aria2c',
                    '--external-downloader-args', f'-c -x {conn} -s {conn} -k 1M']

    # Format selection
    if format_override is not None:
        cmd += ['-f', format_override]
        if not audio_only:
            cmd += ['--merge-output-format', 'mp4', '--remux-video', 'mp4']
            # Same compatibility-first sort as the Python path (parity:
            # without it the fallback silently picked VP9/AV1 regardless of
            # codec preference).
            cmd += ['--format-sort', ','.join(dl.VIDEO_FORMAT_SORT_FIELDS)]
    elif audio_only:
        fmt = dl.AUDIO_FORMATS.get(dl._CURRENT_AUDIO_FORMAT, dl.AUDIO_FORMATS['mp3_vbr'])
        cmd += ['-f', 'bestaudio/best']
        cmd += ['-x', '--audio-format', fmt['codec']]
        if fmt['quality']:
            cmd += ['--audio-quality', fmt['quality']]
        # Raw WAV has no place for embedded covers/metadata via ID3 hooks.
        if dl._mod_mutagen() is not None and fmt['codec'] != 'wav':
            cmd += ['--embed-thumbnail', '--add-metadata']
    else:
        cmd += ['-f', 'bestvideo*+bestaudio/best']
        cmd += ['--merge-output-format', 'mp4', '--remux-video', 'mp4']
        cmd += ['--format-sort', ','.join(dl.VIDEO_FORMAT_SORT_FIELDS)]

    # Concurrency knobs: best-effort, older yt-dlp.exe may not support them
    concurrency_flags = []
    try:
        concurrency_flags += ['--concurrent-fragment-downloads',
                               str(dl._clamp_fragment_downloads(
                                   cfg.get('concurrent_fragment_downloads', 8)))]
    except Exception:
        pass
    try:
        concurrency_flags += ['--http-chunk-size', str(int(cfg.get('http_chunk_size', 1 << 20)))]
    except Exception:
        pass

    full_cmd = cmd + concurrency_flags + [input_query]

    status_callback("yt-dlp.exe downloading...", "#3498db")
    try:
        dl._run_yt_dlp_exe(full_cmd, status_callback=status_callback)
    except RuntimeError as e:
        err_msg = str(e)
        # Retry without the concurrency flags only when yt-dlp.exe genuinely does
        # not understand them (older build). The check must stay narrow: aria2c's
        # "Unrecognized URI or unsupported protocol" error also contains the word
        # "unrecognized", which used to trigger a pointless retry (with the same
        # broken aria2 arguments) instead of letting the aria2 fallback run.
        _lower = err_msg.lower()
        _unknown_option = ("no such option" in _lower
                           or "unrecognized arguments" in _lower)
        if concurrency_flags and _unknown_option and not dl._is_aria2_failure(err_msg):
            status_callback("Retrying without advanced concurrency flags (older yt-dlp.exe)...", "#f39c12")
            dl._run_yt_dlp_exe(cmd + [input_query], status_callback=status_callback)
        else:
            raise


def without_aria2(options: dict) -> dict:
    """Build retry settings without modifying the primary transfer options."""
    native = options.copy()
    native.pop('external_downloader', None)
    native.pop('external_downloader_args', None)
    return native
