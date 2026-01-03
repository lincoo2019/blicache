import requests
from typing import Optional, Generator
from flask import Response
import os
import config
from app.cache_manager import cache, FileCache

def safe_base64(url: str) -> str:
    import hashlib
    return hashlib.md5(url.encode()).hexdigest()

def proxy_video_stream(url: str, cache_key: str, headers: Optional[dict] = None) -> Generator[bytes, None, None]:
    default_headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    if headers:
        default_headers.update(headers)
    
    try:
        response = requests.get(url, headers=default_headers, stream=True, timeout=30)
        response.raise_for_status()
        
        content_type = response.headers.get('Content-Type', 'video/mp4')
        content_length = response.headers.get('Content-Length')
        
        for chunk in response.iter_content(chunk_size=8192):
            if chunk:
                yield chunk
    except requests.RequestException as e:
        raise Exception(f'代理视频流失败: {str(e)}')

def stream_cached_video(cache_key: str, url: str, headers: Optional[dict] = None) -> Response:
    file_path = FileCache.get_file_path(cache_key)
    
    if not os.path.exists(file_path):
        raise Exception('缓存文件不存在')
    
    def generate():
        with open(file_path, 'rb') as f:
            while True:
                chunk = f.read(8192)
                if not chunk:
                    break
                yield chunk
    
    return Response(
        generate(),
        mimetype='video/mp4',
        headers={
            'Content-Type': 'video/mp4',
            'Accept-Ranges': 'bytes',
            'Cache-Control': 'public, max-age=3600'
        }
    )

def proxy_and_cache_video(url: str, cache_key: str, headers: Optional[dict] = None, preload_size: Optional[int] = None) -> Response:
    default_headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    if headers:
        default_headers.update(headers)
    
    file_path = FileCache.get_file_path(cache_key)
    preload_size = preload_size or config.PRELOAD_SIZE
    
    def generate():
        try:
            response = requests.get(url, headers=default_headers, stream=True, timeout=30)
            response.raise_for_status()
            
            content_type = response.headers.get('Content-Type', 'video/mp4')
            
            with open(file_path, 'wb') as f:
                total_written = 0
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        total_written += len(chunk)
                        yield chunk
                        if total_written >= preload_size:
                            break
            
            cache.set(cache_key, {
                'url': url,
                'content_type': content_type,
                'size': total_written
            })
            
        except requests.RequestException as e:
            if os.path.exists(file_path):
                os.remove(file_path)
            raise Exception(f'代理视频失败: {str(e)}')
    
    return Response(
        generate(),
        mimetype='video/mp4',
        headers={
            'Content-Type': 'video/mp4',
            'Accept-Ranges': 'bytes',
            'Cache-Control': 'public, max-age=3600'
        }
    )

def preload_video(url: str, cache_key: str, headers: Optional[dict] = None, preload_size: Optional[int] = None) -> int:
    default_headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    if headers:
        default_headers.update(headers)
    
    file_path = FileCache.get_file_path(cache_key)
    preload_size = preload_size or config.PRELOAD_SIZE
    
    try:
        response = requests.get(url, headers=default_headers, stream=True, timeout=30)
        response.raise_for_status()
        
        content_type = response.headers.get('Content-Type', 'video/mp4')
        
        with open(file_path, 'wb') as f:
            total_written = 0
            for chunk in response.iter_content(chunk_size=8192):
                if chunk:
                    f.write(chunk)
                    total_written += len(chunk)
                    if total_written >= preload_size:
                        break
        
        cache.set(cache_key, {
            'url': url,
            'content_type': content_type,
            'size': total_written
        })
        
        return total_written
    except requests.RequestException as e:
        if os.path.exists(file_path):
            os.remove(file_path)
        raise Exception(f'预加载视频失败: {str(e)}')

import os
