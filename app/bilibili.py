import re
import requests
from typing import Optional, Dict, Any
import config
from app.cache_manager import cache

def extract_bilibili_video_id(url: str, cookie: Optional[str] = None) -> Optional[Dict[str, str]]:
    patterns = [
        r'bilibili\.com/video/([a-zA-Z0-9_-]+)',
        r'b23\.tv/([a-zA-Z0-9_-]+)'
    ]
    
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            bvid = match.group(1)
            break
    else:
        return None
    
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Referer': 'https://www.bilibili.com'
    }
    
    if cookie:
        headers['Cookie'] = cookie
    
    try:
        response = requests.get(f'https://api.bilibili.com/x/web-interface/view?bvid={bvid}', headers=headers)
        response.raise_for_status()
        data = response.json()
        
        if data.get('code') == 0:
            video_data = data.get('data', {})
            aid = video_data.get('aid')
            cid = video_data.get('cid')
            
            if aid and cid:
                return {'aid': str(aid), 'cid': str(cid), 'bvid': bvid}
    except requests.RequestException:
        pass
    
    return None

def get_bilibili_video_url(url: str, cookie: Optional[str] = None, qn: Optional[str] = None) -> Optional[Dict[str, Any]]:
    video_id = extract_bilibili_video_id(url, cookie)
    if not video_id:
        return None
    
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Referer': 'https://www.bilibili.com'
    }
    
    if cookie:
        headers['Cookie'] = cookie
    else:
        sessdata = cache.get('bilibili_sessdata')
        if sessdata:
            headers['Cookie'] = f'SESSDATA={sessdata}'
    
    quality = qn or '127'
    
    try:
        api_url = f'https://api.bilibili.com/x/player/playurl?avid={video_id["aid"]}&cid={video_id["cid"]}&qn={quality}&fnval=16&fnver=0&fourk=1'
        response = requests.get(api_url, headers=headers)
        response.raise_for_status()
        data = response.json()
        
        if data.get('code') == 0:
            play_data = data.get('data', {})
            
            if 'dash' in play_data:
                dash_data = play_data['dash']
                video_streams = dash_data.get('video', [])
                audio_streams = dash_data.get('audio', [])
                
                if video_streams:
                    video_info = video_streams[0]
                    video_url = video_info.get('baseUrl') or video_info.get('base_url')
                    
                    audio_url = None
                    audio_info = None
                    if audio_streams:
                        audio_info = audio_streams[0]
                        audio_url = audio_info.get('baseUrl') or audio_info.get('base_url')
                    
                    return {
                        'type': 'dash',
                        'videoUrl': video_url,
                        'audioUrl': audio_url,
                        'videoInfo': {
                            'width': video_info.get('width'),
                            'height': video_info.get('height'),
                            'codecid': video_info.get('codecid'),
                            'bandwidth': video_info.get('bandwidth')
                        },
                        'audioInfo': {
                            'codecid': audio_info.get('codecid') if audio_info else None,
                            'bandwidth': audio_info.get('bandwidth') if audio_info else None
                        }
                    }
            elif 'durl' in play_data:
                durl_data = play_data['durl'][0]
                return {
                    'type': 'flv',
                    'videoUrl': durl_data['url'],
                    'audioUrl': None,
                    'videoInfo': None,
                    'audioInfo': None
                }
    except requests.RequestException as e:
        print(f'获取Bilibili视频URL失败: {str(e)}')
    
    return None
