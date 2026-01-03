import yt_dlp
from typing import Optional, Dict, Any, List
import config
from app.cache_manager import cache

def get_youtube_video_info(url: str) -> Optional[Dict[str, Any]]:
    cookie = cache.get('youtube_cookie')
    
    ydl_opts = {
        'format': 'best',
        'quiet': True,
        'no_warnings': True,
        'extract_flat': False,
    }
    
    if cookie:
        ydl_opts['cookiefile'] = None
    
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            
            if not info:
                return None
            
            formats = info.get('formats', [])
            
            video_formats = []
            audio_formats = []
            
            for fmt in formats:
                if fmt.get('vcodec') != 'none':
                    video_formats.append({
                        'format_id': fmt.get('format_id'),
                        'ext': fmt.get('ext'),
                        'width': fmt.get('width'),
                        'height': fmt.get('height'),
                        'fps': fmt.get('fps'),
                        'filesize': fmt.get('filesize'),
                        'url': fmt.get('url'),
                        'format_note': fmt.get('format_note'),
                        'vcodec': fmt.get('vcodec'),
                        'acodec': fmt.get('acodec')
                    })
                elif fmt.get('acodec') != 'none':
                    audio_formats.append({
                        'format_id': fmt.get('format_id'),
                        'ext': fmt.get('ext'),
                        'filesize': fmt.get('filesize'),
                        'url': fmt.get('url'),
                        'format_note': fmt.get('format_note'),
                        'acodec': fmt.get('acodec'),
                        'abr': fmt.get('abr')
                    })
            
            return {
                'id': info.get('id'),
                'title': info.get('title'),
                'description': info.get('description'),
                'duration': info.get('duration'),
                'uploader': info.get('uploader'),
                'view_count': info.get('view_count'),
                'thumbnail': info.get('thumbnail'),
                'formats': formats,
                'video_formats': video_formats,
                'audio_formats': audio_formats
            }
    except Exception as e:
        print(f'获取YouTube视频信息失败: {str(e)}')
        return None

def get_youtube_video_url(url: str, quality: str = 'best') -> Optional[Dict[str, Any]]:
    video_info = get_youtube_video_info(url)
    if not video_info:
        return None
    
    video_formats = video_info.get('video_formats', [])
    audio_formats = video_info.get('audio_formats', [])
    
    selected_video = None
    selected_audio = None
    
    if quality == 'best':
        if video_formats:
            selected_video = max(video_formats, key=lambda x: x.get('filesize', 0) or 0)
    else:
        for fmt in video_formats:
            if fmt.get('format_note') == quality or fmt.get('height') == int(quality):
                selected_video = fmt
                break
        
        if not selected_video and video_formats:
            selected_video = video_formats[0]
    
    if audio_formats:
        selected_audio = audio_formats[0]
    
    return {
        'type': 'dash' if selected_audio else 'single',
        'videoUrl': selected_video.get('url') if selected_video else None,
        'audioUrl': selected_audio.get('url') if selected_audio else None,
        'videoInfo': {
            'width': selected_video.get('width') if selected_video else None,
            'height': selected_video.get('height') if selected_video else None,
            'format_id': selected_video.get('format_id') if selected_video else None,
            'ext': selected_video.get('ext') if selected_video else None
        },
        'audioInfo': {
            'format_id': selected_audio.get('format_id') if selected_audio else None,
            'ext': selected_audio.get('ext') if selected_audio else None
        }
    }
