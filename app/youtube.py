import yt_dlp
from typing import Optional, Dict, Any, List
import config
from app.cache_manager import cache
import tempfile
import os
import json
import re

def extract_video_id(url: str) -> Optional[str]:
    """从 YouTube URL 中提取视频 ID"""
    patterns = [
        r'(?:v=|/v/|youtu\.be/|/embed/|/shorts/)([a-zA-Z0-9_-]{11})',
        r'^([a-zA-Z0-9_-]{11})$'
    ]
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None

def parse_cookie_file_content(cookie_content: str) -> str:
    """解析 Netscape 格式的 Cookie 文件内容"""
    lines = cookie_content.split('\n')
    cookies = []
    
    for line in lines:
        line = line.strip()
        if line.startswith('# ') or line == '#' or not line:
            continue
        
        if line.startswith('#HttpOnly_'):
            line = line[10:]
        
        parts = line.split('\t')
        if len(parts) >= 7:
            domain = parts[0]
            cookie_name = parts[5]
            cookie_value = parts[6]
            
            if domain and ('.youtube.com' in domain or 'youtube.com' in domain):
                clean_value = cookie_value.replace('\r', '').replace('\n', '').strip()
                if clean_value and '\x00' not in clean_value:
                    cookies.append(f'{cookie_name}={clean_value}')
    
    return '; '.join(cookies)

def parse_cookie_string(cookie_str: str) -> str:
    """解析 Cookie 字符串，支持多种格式"""
    if not cookie_str or cookie_str == 'test':
        return ''
    
    # 尝试解析 JSON 格式
    try:
        json_data = json.loads(cookie_str)
        cookie = json_data.get('cookie')
        if cookie and cookie != 'test':
            return cookie
    except json.JSONDecodeError:
        pass
    
    # 检查是否是 Netscape 格式（包含制表符）
    if '\t' in cookie_str:
        return parse_cookie_file_content(cookie_str)
    
    # 直接返回 Cookie 字符串
    return cookie_str

def create_netscape_cookie_file(cookie_str: str) -> Optional[str]:
    """创建 Netscape 格式的 Cookie 文件供 yt-dlp 使用"""
    if not cookie_str or cookie_str == 'test':
        return None
    
    # 如果已经是 Netscape 格式，直接写入
    if '\t' in cookie_str and '.youtube.com' in cookie_str:
        cookie_file = tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.txt', encoding='utf-8')
        cookie_file.write(cookie_str)
        cookie_file.close()
        return cookie_file.name
    
    # 解析 Cookie 字符串并转换为 Netscape 格式
    parsed = parse_cookie_string(cookie_str)
    if not parsed:
        return None
    
    # 将 Cookie 字符串转换为 Netscape 格式
    lines = ['# Netscape HTTP Cookie File']
    cookie_pairs = parsed.split('; ')
    
    for pair in cookie_pairs:
        if '=' in pair:
            name, value = pair.split('=', 1)
            name = name.strip()
            value = value.strip()
            if name and value:
                # Netscape 格式: domain, flag, path, secure, expiration, name, value
                lines.append(f'.youtube.com\tTRUE\t/\tTRUE\t0\t{name}\t{value}')
    
    if len(lines) > 1:
        cookie_file = tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.txt', encoding='utf-8')
        cookie_file.write('\n'.join(lines))
        cookie_file.close()
        return cookie_file.name
    
    return None

def get_youtube_video_info(url: str) -> Optional[Dict[str, Any]]:
    """获取 YouTube 视频信息"""
    # 提取视频 ID
    video_id = extract_video_id(url)
    if not video_id:
        print(f'无法从 URL 提取视频 ID: {url}')
        return None
    
    # 确保 URL 格式正确
    if not url.startswith('http'):
        url = f'https://www.youtube.com/watch?v={video_id}'
    
    # 查找 Cookie 文件
    cookie_file_path = None
    possible_cookie_files = [
        os.path.join(os.path.dirname(__file__), '..', 'youtube_cookie.txt'),
        os.path.join(os.path.dirname(__file__), '..', 'youtube_cookie.json'),
        os.path.join(os.path.dirname(__file__), '..', '..', 'video-cache-server', 'youtube_cookie.json'),
    ]
    
    for cookie_path in possible_cookie_files:
        abs_path = os.path.abspath(cookie_path)
        if os.path.exists(abs_path):
            # 检查文件是否是 Netscape 格式
            try:
                with open(abs_path, 'r', encoding='utf-8') as f:
                    content = f.read()
                    if '.youtube.com' in content and '\t' in content:
                        cookie_file_path = abs_path
                        print(f'找到 Cookie 文件: {abs_path}')
                        break
            except:
                pass
    
    # 基础配置
    ydl_opts = {
        'format': 'bestvideo+bestaudio/best',
        'quiet': True,
        'no_warnings': True,
        'extract_flat': False,
        'ignoreerrors': False,
        'no_color': True,
        'geo_bypass': True,
        'socket_timeout': 30,
        # 启用远程组件来解决 JS 挑战
        'remote_components': 'ejs:github',
        # 使用 tv 客户端获取更多格式
        'extractor_args': {
            'youtube': {
                'player_client': ['tv', 'android_sdkless'],
            }
        },
        'http_headers': {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5',
        },
    }
    
    # 使用找到的 Cookie 文件
    if cookie_file_path:
        ydl_opts['cookiefile'] = cookie_file_path
        print(f'使用 Cookie 文件: {cookie_file_path}')
    
    try:
        print(f'开始获取 YouTube 视频信息: {url}')
        
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            
            if not info:
                print('yt-dlp 未返回视频信息')
                return None
            
            formats = info.get('formats', [])
            print(f'获取到 {len(formats)} 个格式')
            
            video_formats = []
            audio_formats = []
            
            for fmt in formats:
                vcodec = fmt.get('vcodec', 'none')
                acodec = fmt.get('acodec', 'none')
                
                # 视频格式（包含视频编码）
                if vcodec and vcodec != 'none':
                    video_formats.append({
                        'format_id': fmt.get('format_id'),
                        'ext': fmt.get('ext'),
                        'width': fmt.get('width'),
                        'height': fmt.get('height'),
                        'fps': fmt.get('fps'),
                        'filesize': fmt.get('filesize') or fmt.get('filesize_approx'),
                        'url': fmt.get('url'),
                        'format_note': fmt.get('format_note'),
                        'vcodec': vcodec,
                        'acodec': acodec,
                        'tbr': fmt.get('tbr'),
                        'vbr': fmt.get('vbr'),
                        'abr': fmt.get('abr'),
                        'quality': fmt.get('quality'),
                    })
                # 纯音频格式
                elif acodec and acodec != 'none':
                    audio_formats.append({
                        'format_id': fmt.get('format_id'),
                        'ext': fmt.get('ext'),
                        'filesize': fmt.get('filesize') or fmt.get('filesize_approx'),
                        'url': fmt.get('url'),
                        'format_note': fmt.get('format_note'),
                        'acodec': acodec,
                        'abr': fmt.get('abr'),
                        'asr': fmt.get('asr'),
                    })
            
            # 按分辨率排序视频格式
            video_formats.sort(key=lambda x: (x.get('height') or 0, x.get('width') or 0), reverse=True)
            # 按比特率排序音频格式
            audio_formats.sort(key=lambda x: x.get('abr') or 0, reverse=True)
            
            print(f'视频格式: {len(video_formats)}, 音频格式: {len(audio_formats)}')
            
            result = {
                'id': info.get('id'),
                'title': info.get('title'),
                'description': info.get('description'),
                'duration': info.get('duration'),
                'uploader': info.get('uploader') or info.get('channel'),
                'view_count': info.get('view_count'),
                'thumbnail': info.get('thumbnail'),
                'formats': formats,
                'video_formats': video_formats,
                'audio_formats': audio_formats,
                'is_live': info.get('is_live', False),
            }
            
            return result
            
    except yt_dlp.utils.DownloadError as e:
        error_msg = str(e)
        print(f'yt-dlp 下载错误: {error_msg}')
        
        # 检查是否是需要登录的错误
        if 'Sign in' in error_msg or 'login' in error_msg.lower():
            print('视频需要登录才能观看，请设置有效的 YouTube Cookie')
        elif 'Video unavailable' in error_msg:
            print('视频不可用，可能已被删除或设为私有')
        elif 'age' in error_msg.lower():
            print('视频有年龄限制，需要登录')
        
        return None
    except Exception as e:
        print(f'获取 YouTube 视频信息失败: {str(e)}')
        import traceback
        traceback.print_exc()
        return None
    # 注意：不删除 cookie 文件，因为我们使用的是已存在的文件而不是临时文件

def get_available_qualities(video_info: Dict[str, Any]) -> List[Dict[str, Any]]:
    """获取可用的视频质量选项"""
    video_formats = video_info.get('video_formats', [])
    
    # 按分辨率分组
    quality_map = {}
    for fmt in video_formats:
        height = fmt.get('height')
        if not height:
            continue
        
        quality_key = f'{height}p'
        if quality_key not in quality_map:
            quality_map[quality_key] = {
                'quality': quality_key,
                'height': height,
                'formats': []
            }
        
        quality_map[quality_key]['formats'].append({
            'format_id': fmt.get('format_id'),
            'ext': fmt.get('ext'),
            'vcodec': fmt.get('vcodec'),
            'fps': fmt.get('fps'),
            'filesize': fmt.get('filesize'),
            'tbr': fmt.get('tbr'),
            'has_audio': fmt.get('acodec') and fmt.get('acodec') != 'none',
        })
    
    # 排序并返回
    qualities = sorted(quality_map.values(), key=lambda x: x['height'], reverse=True)
    return qualities


def get_youtube_video_url(
    url: str, 
    quality: str = 'best',
    format_id: str = None,
    prefer_codec: str = None,
    prefer_ext: str = None,
    audio_quality: str = 'best'
) -> Optional[Dict[str, Any]]:
    """
    获取 YouTube 视频播放 URL
    
    参数:
        url: YouTube 视频 URL
        quality: 视频质量选项
            - 'best': 最高质量
            - 'worst': 最低质量  
            - '1080', '720', '480', '360', '240', '144': 指定分辨率
            - '1080p', '720p' 等: 带 p 后缀的分辨率
        format_id: 直接指定 format_id（优先级最高）
        prefer_codec: 优先选择的视频编码 ('avc1', 'vp9', 'av01')
        prefer_ext: 优先选择的容器格式 ('mp4', 'webm')
        audio_quality: 音频质量 ('best', 'worst', 或具体 format_id)
    """
    video_info = get_youtube_video_info(url)
    if not video_info:
        return None
    
    video_formats = video_info.get('video_formats', [])
    audio_formats = video_info.get('audio_formats', [])
    
    selected_video = None
    selected_audio = None
    
    # 1. 如果指定了 format_id，直接查找
    if format_id:
        for fmt in video_formats:
            if fmt.get('format_id') == format_id:
                selected_video = fmt
                break
        if not selected_video:
            # 也检查是否是音频 format_id
            for fmt in audio_formats:
                if fmt.get('format_id') == format_id:
                    # 返回纯音频
                    return {
                        'type': 'audio_only',
                        'videoUrl': None,
                        'audioUrl': fmt.get('url'),
                        'videoInfo': None,
                        'audioInfo': {
                            'format_id': fmt.get('format_id'),
                            'ext': fmt.get('ext'),
                            'acodec': fmt.get('acodec'),
                            'abr': fmt.get('abr'),
                            'asr': fmt.get('asr'),
                        },
                        'title': video_info.get('title'),
                        'duration': video_info.get('duration'),
                        'thumbnail': video_info.get('thumbnail'),
                    }
    
    # 2. 根据 quality 参数筛选
    if not selected_video:
        # 处理 quality 参数
        quality = quality.lower().strip()
        
        # 移除 'p' 后缀
        if quality.endswith('p'):
            quality = quality[:-1]
        
        # 应用编码和格式偏好过滤
        filtered_formats = video_formats.copy()
        
        if prefer_codec:
            codec_filtered = [f for f in filtered_formats if prefer_codec.lower() in (f.get('vcodec') or '').lower()]
            if codec_filtered:
                filtered_formats = codec_filtered
        
        if prefer_ext:
            ext_filtered = [f for f in filtered_formats if f.get('ext') == prefer_ext.lower()]
            if ext_filtered:
                filtered_formats = ext_filtered
        
        if quality == 'best':
            # 选择最高分辨率
            if filtered_formats:
                # 优先选择有音频的格式
                combined = [f for f in filtered_formats if f.get('acodec') and f.get('acodec') != 'none']
                if combined:
                    selected_video = combined[0]
                else:
                    selected_video = filtered_formats[0]
        
        elif quality == 'worst':
            # 选择最低分辨率
            if filtered_formats:
                sorted_formats = sorted(filtered_formats, key=lambda x: (x.get('height') or 0, x.get('width') or 0))
                selected_video = sorted_formats[0]
        
        elif quality.isdigit():
            # 按分辨率选择
            target_height = int(quality)
            
            # 精确匹配
            exact_matches = [f for f in filtered_formats if f.get('height') == target_height]
            if exact_matches:
                selected_video = exact_matches[0]
            else:
                # 选择最接近的
                if filtered_formats:
                    sorted_by_diff = sorted(filtered_formats, key=lambda x: abs((x.get('height') or 0) - target_height))
                    selected_video = sorted_by_diff[0]
        
        else:
            # 按 format_note 选择
            for fmt in filtered_formats:
                if fmt.get('format_note') == quality:
                    selected_video = fmt
                    break
            if not selected_video and filtered_formats:
                selected_video = filtered_formats[0]
    
    # 3. 选择音频
    if selected_video and (not selected_video.get('acodec') or selected_video.get('acodec') == 'none'):
        if audio_formats:
            if audio_quality == 'best':
                selected_audio = audio_formats[0]  # 已按比特率排序
            elif audio_quality == 'worst':
                selected_audio = audio_formats[-1]
            elif audio_quality.isdigit() or audio_quality.startswith('1') or audio_quality.startswith('2'):
                # 按 format_id 选择
                for fmt in audio_formats:
                    if fmt.get('format_id') == audio_quality:
                        selected_audio = fmt
                        break
                if not selected_audio:
                    selected_audio = audio_formats[0]
            else:
                selected_audio = audio_formats[0]
    
    if not selected_video:
        print('未找到可用的视频格式')
        return None
    
    return {
        'type': 'dash' if selected_audio else 'single',
        'videoUrl': selected_video.get('url'),
        'audioUrl': selected_audio.get('url') if selected_audio else None,
        'videoInfo': {
            'width': selected_video.get('width'),
            'height': selected_video.get('height'),
            'format_id': selected_video.get('format_id'),
            'ext': selected_video.get('ext'),
            'vcodec': selected_video.get('vcodec'),
            'acodec': selected_video.get('acodec'),
            'fps': selected_video.get('fps'),
            'tbr': selected_video.get('tbr'),
            'filesize': selected_video.get('filesize'),
        },
        'audioInfo': {
            'format_id': selected_audio.get('format_id') if selected_audio else None,
            'ext': selected_audio.get('ext') if selected_audio else None,
            'acodec': selected_audio.get('acodec') if selected_audio else None,
            'abr': selected_audio.get('abr') if selected_audio else None,
            'asr': selected_audio.get('asr') if selected_audio else None,
        } if selected_audio else None,
        'title': video_info.get('title'),
        'duration': video_info.get('duration'),
        'thumbnail': video_info.get('thumbnail'),
        'available_qualities': get_available_qualities(video_info),
    }
