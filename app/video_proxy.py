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
    
    file_size = os.path.getsize(file_path)
    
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
            'Content-Length': str(file_size),
            'Accept-Ranges': 'bytes',
            'Cache-Control': 'public, max-age=3600'
        }
    )

def proxy_and_cache_video(url: str, cache_key: str, headers: Optional[dict] = None, preload_size: Optional[int] = None) -> Response:
    """代理视频流并缓存，支持完整传输"""
    default_headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    if headers:
        default_headers.update(headers)
    
    file_path = FileCache.get_file_path(cache_key)
    
    def generate():
        try:
            response = requests.get(url, headers=default_headers, stream=True, timeout=60)
            response.raise_for_status()
            
            content_type = response.headers.get('Content-Type', 'video/mp4')
            content_length = response.headers.get('Content-Length')
            
            print(f'开始代理视频: {url[:100]}...')
            print(f'Content-Type: {content_type}, Content-Length: {content_length}')
            
            with open(file_path, 'wb') as f:
                total_written = 0
                for chunk in response.iter_content(chunk_size=65536):  # 增大块大小提高效率
                    if chunk:
                        f.write(chunk)
                        total_written += len(chunk)
                        yield chunk
            
            print(f'视频代理完成，总大小: {total_written} 字节')
            
            cache.set(cache_key, {
                'url': url,
                'content_type': content_type,
                'size': total_written
            })
            
        except requests.RequestException as e:
            print(f'代理视频失败: {str(e)}')
            if os.path.exists(file_path):
                os.remove(file_path)
            raise Exception(f'代理视频失败: {str(e)}')
    
    # 先获取视频信息以设置正确的响应头
    try:
        head_response = requests.head(url, headers=default_headers, timeout=10, allow_redirects=True)
        content_type = head_response.headers.get('Content-Type', 'video/mp4')
        content_length = head_response.headers.get('Content-Length')
    except:
        content_type = 'video/mp4'
        content_length = None
    
    response_headers = {
        'Content-Type': content_type,
        'Accept-Ranges': 'bytes',
        'Cache-Control': 'public, max-age=3600'
    }
    
    if content_length:
        response_headers['Content-Length'] = content_length
    
    return Response(
        generate(),
        mimetype=content_type,
        headers=response_headers
    )

def preload_video(url: str, cache_key: str, headers: Optional[dict] = None, preload_size: Optional[int] = None) -> int:
    """预加载视频的前几MB数据"""
    default_headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    if headers:
        default_headers.update(headers)
    
    file_path = FileCache.get_file_path(cache_key)
    preload_size = preload_size or config.PRELOAD_SIZE
    
    try:
        response = requests.get(url, headers=default_headers, stream=True, timeout=60)
        response.raise_for_status()
        
        content_type = response.headers.get('Content-Type', 'video/mp4')
        
        print(f'开始预加载视频: {url[:100]}...')
        
        with open(file_path, 'wb') as f:
            total_written = 0
            for chunk in response.iter_content(chunk_size=65536):
                if chunk:
                    f.write(chunk)
                    total_written += len(chunk)
                    if total_written >= preload_size:
                        break
        
        print(f'预加载完成，大小: {total_written} 字节')
        
        cache.set(cache_key, {
            'url': url,
            'content_type': content_type,
            'size': total_written,
            'preloaded': True
        })
        
        return total_written
    except requests.RequestException as e:
        print(f'预加载视频失败: {str(e)}')
        if os.path.exists(file_path):
            os.remove(file_path)
        raise Exception(f'预加载视频失败: {str(e)}')
