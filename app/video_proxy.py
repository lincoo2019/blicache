import requests
from typing import Optional, Generator
from flask import Response, request
import os
import config
from app.cache_manager import cache, FileCache
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import urllib3

# 禁用 SSL 警告
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

def safe_base64(url: str) -> str:
    import hashlib
    return hashlib.md5(url.encode()).hexdigest()

# 创建 session，禁用 SSL 验证
session = requests.Session()
retry_strategy = Retry(
    total=3,
    backoff_factor=1,
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["HEAD", "GET", "OPTIONS"]
)
adapter = HTTPAdapter(
    max_retries=retry_strategy,
    pool_connections=100,
    pool_maxsize=100,
    pool_block=False
)
session.mount("http://", adapter)
session.mount("https://", adapter)
session.verify = False  # 禁用 SSL 验证

def get_bilibili_headers(cookie: Optional[str] = None) -> dict:
    """获取 Bilibili 请求头"""
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': '*/*',
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
        'Referer': 'https://www.bilibili.com',
        'Origin': 'https://www.bilibili.com',
    }
    if cookie:
        # 确保 Cookie 格式正确
        if not cookie.startswith('SESSDATA='):
            headers['Cookie'] = f'SESSDATA={cookie}'
        else:
            headers['Cookie'] = cookie
    return headers

def stream_cached_video(cache_key: str, url: str, headers: Optional[dict] = None) -> Response:
    """从缓存流式传输视频"""
    file_path = FileCache.get_file_path(cache_key)
    
    if not os.path.exists(file_path):
        raise Exception('缓存文件不存在')
    
    file_size = os.path.getsize(file_path)
    
    # 处理 Range 请求
    range_header = request.headers.get('Range')
    
    if range_header:
        # 解析 Range 头
        import re
        match = re.search(r'bytes=(\d+)-(\d*)', range_header)
        if match:
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else file_size - 1
            
            if start >= file_size:
                return Response('', status=416)
            
            end = min(end, file_size - 1)
            length = end - start + 1
            
            def generate_range():
                with open(file_path, 'rb') as f:
                    f.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk_size = min(65536, remaining)
                        chunk = f.read(chunk_size)
                        if not chunk:
                            break
                        remaining -= len(chunk)
                        yield chunk
            
            return Response(
                generate_range(),
                status=206,
                mimetype='video/mp4',
                headers={
                    'Content-Type': 'video/mp4',
                    'Content-Length': str(length),
                    'Content-Range': f'bytes {start}-{end}/{file_size}',
                    'Accept-Ranges': 'bytes',
                    'Cache-Control': 'public, max-age=3600'
                }
            )
    
    def generate():
        with open(file_path, 'rb') as f:
            while True:
                chunk = f.read(65536)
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
    """代理视频流并缓存"""
    default_headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': '*/*',
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
    }
    if headers:
        default_headers.update(headers)
    
    file_path = FileCache.get_file_path(cache_key)
    
    # 先发起请求获取响应头
    try:
        response = session.get(url, headers=default_headers, stream=True, timeout=30, verify=False)
        
        if response.status_code == 403:
            error_msg = f'HTTP 403 Forbidden - 可能需要登录或 Cookie 已过期'
            print(f'代理视频失败: {error_msg}')
            return Response(error_msg, status=403, mimetype='text/plain')
        
        if response.status_code != 200 and response.status_code != 206:
            error_msg = f'HTTP {response.status_code}'
            print(f'代理视频失败: {error_msg}')
            return Response(error_msg, status=response.status_code, mimetype='text/plain')
        
        content_type = response.headers.get('Content-Type', 'video/mp4')
        content_length = response.headers.get('Content-Length')
        
        print(f'开始代理视频: {url[:80]}...')
        print(f'Content-Type: {content_type}, Content-Length: {content_length}')
        
        def generate():
            try:
                total_written = 0
                with open(file_path, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=65536):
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
                
            except Exception as e:
                print(f'代理视频流失败: {str(e)}')
                if os.path.exists(file_path):
                    try:
                        os.remove(file_path)
                    except:
                        pass
        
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
        
    except requests.RequestException as e:
        error_msg = f'请求失败: {str(e)}'
        print(f'代理视频失败: {error_msg}')
        return Response(error_msg, status=500, mimetype='text/plain')

def preload_video(url: str, cache_key: str, headers: Optional[dict] = None, preload_size: Optional[int] = None) -> int:
    """预加载视频的前几MB数据"""
    default_headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': '*/*',
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
    }
    if headers:
        default_headers.update(headers)
    
    file_path = FileCache.get_file_path(cache_key)
    preload_size = preload_size or config.PRELOAD_SIZE
    
    try:
        response = session.get(url, headers=default_headers, stream=True, timeout=60, verify=False)
        response.raise_for_status()
        
        content_type = response.headers.get('Content-Type', 'video/mp4')
        
        print(f'开始预加载视频: {url[:80]}...')
        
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
