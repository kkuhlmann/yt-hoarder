"""What an uploaded file really is, and its picture.

Every command here opens only the one file it is given; see .claude/rules/uploads.md.
"""

import json
import math
import os
import subprocess
from dataclasses import dataclass

from logger import logger
from models import MediaType

FFPROBE_TIMEOUT_SECONDS = 60
FFMPEG_THUMBNAIL_TIMEOUT_SECONDS = 60
THUMBNAIL_MAX_WIDTH = 1280
THUMBNAIL_LATEST_SECONDS = 30

_MEDIA_FORMATS = (
    'mp3',
    'mov',
    'flac',
    'wav',
    'aac',
    'ac3',
    'aiff',
    'amr',
    'ape',
    'asf',
    'au',
    'avi',
    'caf',
    'dts',
    'eac3',
    'flv',
    'matroska',
    'mpeg',
    'mpegts',
    'ogg',
    'rm',
    'tta',
    'w64',
    'wv',
)
ONLY_THIS_FILE = (
    '-protocol_whitelist',
    'file',
    '-format_whitelist',
    ','.join(_MEDIA_FORMATS),
)

_PICTURE_BRANDS = frozenset(
    {'avif', 'avis', 'heic', 'heix', 'heim', 'heis', 'hevc', 'hevx', 'mif1', 'msf1'}
)
_QUICKTIME_BRAND = 'qt'

_PLAYABLE_VIDEO = frozenset({'h264', 'hevc'})
_PLAYABLE_AUDIO = frozenset({'aac'})
_EIGHT_BIT_420 = frozenset({'yuv420p', 'yuvj420p'})


@dataclass(frozen=True)
class MediaProbe:
    formats: frozenset[str]
    brand: str
    duration: float | None
    audio: tuple[str, ...]
    video: tuple[str, ...]
    cover: int | None
    pixel_format: str | None = None

    @property
    def media_type(self) -> MediaType:
        return MediaType.VIDEO if self.video else MediaType.AUDIO

    @property
    def is_mp4(self) -> bool:
        return 'mp4' in self.formats and self.brand not in ('', _QUICKTIME_BRAND)

    @property
    def main_video_fits_mp4(self) -> bool:
        return self.video[0] in _PLAYABLE_VIDEO and self.pixel_format in _EIGHT_BIT_420

    @property
    def main_audio_fits_mp4(self) -> bool:
        return self.audio[0] in _PLAYABLE_AUDIO


def probe_media(path: str) -> MediaProbe | None:
    """Look into the file, whatever its name; None if it is no audio or video."""
    result = subprocess.run(
        [
            'ffprobe',
            '-v',
            'error',
            *ONLY_THIS_FILE,
            '-show_entries',
            'format=format_name,duration:format_tags=major_brand'
            ':stream=index,codec_type,codec_name,pix_fmt:stream_disposition=attached_pic',
            '-of',
            'json',
            f'file:{path}',
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=FFPROBE_TIMEOUT_SECONDS,
        check=False,
    )
    if result.returncode != 0:
        logger.info(f'No media in {path}: {result.stderr.decode(errors="replace").strip()}')
        return None
    found = json.loads(result.stdout)
    container = found.get('format', {})
    brand = container.get('tags', {}).get('major_brand', '').strip()
    if brand in _PICTURE_BRANDS:
        return None

    streams = found.get('streams', [])
    pictures = [s for s in streams if s.get('disposition', {}).get('attached_pic')]
    moving = [s for s in streams if s.get('codec_type') == 'video' and s not in pictures]
    probe = MediaProbe(
        formats=frozenset(container.get('format_name', '').split(',')),
        brand=brand,
        duration=_duration(container.get('duration')),
        audio=_codecs(streams, 'audio'),
        video=_codecs(moving, 'video'),
        cover=pictures[0]['index'] if pictures else None,
        pixel_format=moving[0].get('pix_fmt') if moving else None,
    )
    return probe if probe.audio or probe.video else None


def _codecs(streams: list[dict], kind: str) -> tuple[str, ...]:
    return tuple(s.get('codec_name', 'unknown') for s in streams if s.get('codec_type') == kind)


def _duration(value: str | None) -> float | None:
    try:
        seconds = float(value or 0)
    except ValueError:
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


def extension_if_kept(probe: MediaProbe) -> str | None:
    """The file ending under which the file is stored as it is, or None if it has to be converted.

    What plays in every browser without a conversion: MP3, AAC in M4A, FLAC, WAV (PCM), and
    MP4 with H.264 or HEVC video and AAC or no sound.
    """
    audio, video = set(probe.audio), set(probe.video)
    if video:
        plays = probe.is_mp4 and video <= _PLAYABLE_VIDEO and audio <= _PLAYABLE_AUDIO
        return 'mp4' if plays else None
    if probe.is_mp4 and audio == _PLAYABLE_AUDIO:
        return 'm4a'
    if 'mp3' in probe.formats and audio == {'mp3'}:
        return 'mp3'
    if 'flac' in probe.formats and audio == {'flac'}:
        return 'flac'
    if 'wav' in probe.formats and all(_is_linear_pcm(codec) for codec in audio):
        return 'wav'
    return None


def _is_linear_pcm(codec: str) -> bool:
    return codec.startswith(('pcm_s', 'pcm_u', 'pcm_f'))


def extract_thumbnail(path: str, probe: MediaProbe, dest: str) -> str | None:
    """Write the embedded cover, or a frame of the video, to `dest` as a JPEG.

    Returns `dest`, or None when there is no picture or it can't be read: an item does
    without one.
    """
    if probe.cover is None and not probe.video:
        return None
    if probe.cover is None:
        picture = '0:V:0'
        seek = ['-ss', f'{min((probe.duration or 0) / 10, THUMBNAIL_LATEST_SECONDS):.3f}']
    else:
        picture = f'0:{probe.cover}'
        seek = []
    try:
        subprocess.run(
            [
                'ffmpeg',
                '-nostdin',
                '-v',
                'error',
                '-y',
                *ONLY_THIS_FILE,
                *seek,
                '-i',
                f'file:{path}',
                '-map',
                picture,
                '-frames:v',
                '1',
                '-vf',
                f"scale='min({THUMBNAIL_MAX_WIDTH},iw)':-2",
                '-c:v',
                'mjpeg',
                '-f',
                'mjpeg',
                f'file:{dest}',
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=FFMPEG_THUMBNAIL_TIMEOUT_SECONDS,
            check=True,
        )
        return dest if os.path.getsize(dest) > 0 else None
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning(f'No thumbnail from {path}: {e}')
        return None
