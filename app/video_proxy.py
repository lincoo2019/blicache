import requests
from typing import Optional, Generator
from flask import Response, request
import os
import config
from app.cache_manager import cache, FileCache
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
import urllib3
from collections import defaultdict
from threading import Lock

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

_file_write_locks = defaultdict(Lock)
_download_state_locks = defaultdict(Lock)

def _set_cache_info(cache_key: str, updates: dict) -> None:
    existing = cache.get(cache_key)
    if existing and isinstance(existing, dict):
        merged = dict(existing)
        merged.update(updates)
        cache.set(cache_key, merged)
        FileCache.write_meta(cache_key, merged)
    else:
        cache.set(cache_key, updates)
        FileCache.write_meta(cache_key, updates)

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

def stream_cached_video(cache_key: str, url: str, headers: Optional[dict] = None, total_size: Optional[int] = None) -> Response:
    """从缓存流式传输视频
    
    Args:
        cache_key: 缓存键
        url: 视频URL
        headers: 请求头
        total_size: 完整文件大小（用于不完整缓存）
    """
    file_path = FileCache.get_file_path(cache_key)
    
    if not os.path.exists(file_path):
        raise Exception('缓存文件不存在')
    
    file_size = os.path.getsize(file_path)
    
    # 尝试从缓存信息中获取总文件大小
    if total_size is None:
        cache_info = cache.get(cache_key)
        if cache_info and 'total_size' in cache_info:
            total_size = cache_info['total_size']
            print(f'从缓存信息获取总文件大小: {total_size}')
    
    if total_size is not None and file_size > total_size:
        print(f'⚠️  检测到缓存文件大于total_size ({file_size} > {total_size})，将截断修正')
        try:
            lock = _file_write_locks[file_path]
            with lock:
                current_size = os.path.getsize(file_path)
                if current_size > total_size:
                    with open(file_path, 'r+b') as f:
                        f.truncate(total_size)
                    file_size = total_size
                    cache_info = cache.get(cache_key)
                    _set_cache_info(cache_key, {
                        'url': url,
                        'content_type': cache_info.get('content_type') if isinstance(cache_info, dict) else None,
                        'size': file_size,
                        'total_size': total_size
                    })
        except Exception:
            total_size = None
    
    cache_info = cache.get(cache_key) or FileCache.read_meta(cache_key)
    cached_content_type = None
    if cache_info and isinstance(cache_info, dict):
        cached_content_type = cache_info.get('content_type')

    if not cached_content_type:
        if 'audio' in cache_key:
            cached_content_type = 'audio/mp4'
        else:
            cached_content_type = 'video/mp4'

    total_file_size = total_size if total_size is not None else file_size
    
    # 处理 Range 请求
    range_header = request.headers.get('Range')
    
    if range_header:
        # 解析 Range 头
        import re
        match = re.search(r'bytes=(\d+)-(\d*)', range_header)
        if match:
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else (total_file_size - 1 if total_file_size > 0 else file_size - 1)
            
            if start >= file_size:
                return Response('', status=416)
            
            end = min(end, file_size - 1)
            length = end - start + 1
            
            def generate_range():
                with open(file_path, 'rb') as f:
                    f.seek(start)
                    remaining = length
                    while remaining > 0:
                        chunk_size = min(262144, remaining)  # 从64KB增加到256KB
                        chunk = f.read(chunk_size)
                        if not chunk:
                            break
                        remaining -= len(chunk)
                        yield chunk
            
            return Response(
                generate_range(),
                status=206,
                mimetype=cached_content_type,
                headers={
                    'Content-Type': cached_content_type,
                    'Content-Length': str(length),
                    'Content-Range': f'bytes {start}-{end}/{total_file_size}',
                    'Accept-Ranges': 'bytes',
                    'Cache-Control': 'public, max-age=86400',  # 增加到24小时
                    'X-Accel-Buffering': 'no'  # 禁用nginx缓冲
                }
            )
    
    def generate():
        with open(file_path, 'rb') as f:
            while True:
                chunk = f.read(262144)  # 从64KB增加到256KB
                if not chunk:
                    break
                yield chunk
    
    return Response(
        generate(),
        mimetype=cached_content_type,
        headers={
            'Content-Type': cached_content_type,
            'Content-Length': str(file_size),
            'Accept-Ranges': 'bytes',
            'Cache-Control': 'public, max-age=86400',  # 增加到24小时
            'X-Accel-Buffering': 'no'  # 禁用nginx缓冲
        }
    )

def _parse_range_header(range_header: str) -> tuple[Optional[int], Optional[int]]:
    import re
    match = re.search(r'bytes=(\d+)-(\d*)', range_header)
    if not match:
        return None, None
    start = int(match.group(1))
    end = int(match.group(2)) if match.group(2) else None
    return start, end

def _extract_total_size_from_content_range(content_range: Optional[str]) -> Optional[int]:
    if not content_range:
        return None
    import re
    match = re.search(r'/(\d+)$', content_range)
    if not match:
        return None
    try:
        return int(match.group(1))
    except Exception:
        return None

def _get_total_size_via_head(url: str, headers: dict) -> Optional[int]:
    try:
        head_response = session.head(url, headers=headers, timeout=15, verify=False, allow_redirects=True)
        if head_response.status_code >= 400:
            return None
        content_length = head_response.headers.get('Content-Length')
        if not content_length:
            return None
        return int(content_length)
    except Exception:
        return None

def _get_total_size_via_range_probe(url: str, headers: dict) -> Optional[int]:
    request_headers = headers.copy()
    request_headers['Range'] = 'bytes=0-0'
    upstream = None
    try:
        upstream = session.get(url, headers=request_headers, stream=True, timeout=15, verify=False, allow_redirects=True)
        if upstream.status_code not in [200, 206]:
            return None
        total_size = _extract_total_size_from_content_range(upstream.headers.get('Content-Range'))
        if total_size is None:
            content_length = upstream.headers.get('Content-Length')
            if content_length and upstream.status_code == 200:
                try:
                    total_size = int(content_length)
                except Exception:
                    total_size = None
        return total_size
    except Exception:
        return None
    finally:
        try:
            if upstream is not None:
                upstream.close()
        except Exception:
            pass

def _proxy_range_passthrough(url: str, headers: dict, range_header: str, fallback_content_type: Optional[str] = None) -> Response:
    request_headers = headers.copy()
    request_headers['Range'] = range_header
    try:
        upstream = session.get(url, headers=request_headers, stream=True, timeout=30, verify=False, allow_redirects=True)
        if upstream.status_code not in [200, 206]:
            error_msg = f'HTTP {upstream.status_code}'
            print(f'代理 Range 请求失败: {error_msg}')
            return Response(error_msg, status=upstream.status_code, mimetype='text/plain')

        content_type = upstream.headers.get('Content-Type', 'application/octet-stream')
        if fallback_content_type and (not content_type or content_type == 'application/octet-stream'):
            content_type = fallback_content_type
        response_headers = {
            'Content-Type': content_type,
            'Accept-Ranges': 'bytes',
            'Cache-Control': 'public, max-age=3600'
        }
        if upstream.headers.get('Content-Range'):
            response_headers['Content-Range'] = upstream.headers.get('Content-Range')
        if upstream.headers.get('Content-Length'):
            response_headers['Content-Length'] = upstream.headers.get('Content-Length')

        def generate():
            try:
                for chunk in upstream.iter_content(chunk_size=65536):
                    if chunk:
                        yield chunk
            except Exception as e:
                print(f'流式传输数据时出错: {str(e)}')
            finally:
                try:
                    upstream.close()
                except Exception:
                    pass

        return Response(
            generate(),
            status=206 if upstream.status_code == 206 else 200,
            mimetype=content_type,
            headers=response_headers
        )
    except requests.RequestException as e:
        error_msg = f'请求失败: {str(e)}'
        print(f'代理 Range 请求异常: {error_msg}')
        return Response(error_msg, status=500, mimetype='text/plain')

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
                
                _set_cache_info(cache_key, {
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
        
        _set_cache_info(cache_key, {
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

def download_to_completion(url: str, cache_key: str, headers: Optional[dict] = None) -> dict:
    default_headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': '*/*',
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
    }
    if headers:
        default_headers.update(headers)

    file_path = FileCache.get_file_path(cache_key)

    state_lock = _download_state_locks[cache_key]
    with state_lock:
        latest = cache.get(cache_key)
        if latest and isinstance(latest, dict) and latest.get('downloading'):
            return {'cache_key': cache_key, 'status': 'downloading'}
        _set_cache_info(cache_key, {
            'url': url,
            'content_type': latest.get('content_type') if isinstance(latest, dict) else None,
            'size': latest.get('size') if isinstance(latest, dict) else None,
            'total_size': latest.get('total_size') if isinstance(latest, dict) else None,
            'downloading': True
        })

    try:
        lock = _file_write_locks[file_path]
        with lock:
            current_size = os.path.getsize(file_path) if os.path.exists(file_path) else 0

        total_size = None
        cache_info = cache.get(cache_key)
        if cache_info and isinstance(cache_info, dict):
            total_size = cache_info.get('total_size') or cache_info.get('expected_size')

        if total_size is None:
            total_size = _get_total_size_via_head(url, default_headers)
        if total_size is None:
            total_size = _get_total_size_via_range_probe(url, default_headers)

        if total_size is not None and current_size >= total_size:
            _set_cache_info(cache_key, {
                'url': url,
                'content_type': cache_info.get('content_type') if isinstance(cache_info, dict) else None,
                'size': current_size,
                'total_size': total_size,
                'downloading': False
            })
            return {'cache_key': cache_key, 'status': 'hit', 'cached_size': current_size, 'total_size': total_size}

        request_headers = default_headers.copy()
        request_headers['Range'] = f'bytes={current_size}-'
        response = session.get(url, headers=request_headers, stream=True, timeout=60, verify=False, allow_redirects=True)

        if response.status_code == 416:
            final_total = _extract_total_size_from_content_range(response.headers.get('Content-Range'))
            _set_cache_info(cache_key, {
                'url': url,
                'content_type': cache_info.get('content_type') if isinstance(cache_info, dict) else None,
                'size': current_size,
                'total_size': final_total or total_size or current_size,
                'downloading': False
            })
            return {'cache_key': cache_key, 'status': 'hit', 'cached_size': current_size, 'total_size': final_total or total_size}

        if response.status_code not in [200, 206]:
            return {'cache_key': cache_key, 'status': 'error', 'http_status': response.status_code}

        content_type = response.headers.get('Content-Type') or (cache_info.get('content_type') if isinstance(cache_info, dict) else None) or ('audio/mp4' if 'audio' in cache_key else 'video/mp4')
        content_range = response.headers.get('Content-Range')
        total_from_range = _extract_total_size_from_content_range(content_range)
        if total_from_range is None and response.headers.get('Content-Length'):
            try:
                total_from_range = int(response.headers['Content-Length']) + current_size
            except Exception:
                total_from_range = None
        effective_total = total_from_range or total_size

        written = current_size
        lock = _file_write_locks[file_path]
        with lock:
            with open(file_path, 'ab') as f:
                for chunk in response.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    if effective_total is not None:
                        remaining = effective_total - written
                        if remaining <= 0:
                            break
                        if len(chunk) > remaining:
                            chunk = chunk[:remaining]
                    f.write(chunk)
                    written += len(chunk)

            if effective_total is not None and written > effective_total:
                with open(file_path, 'r+b') as f:
                    f.truncate(effective_total)
                written = effective_total

        _set_cache_info(cache_key, {
            'url': url,
            'content_type': content_type,
            'size': written,
            'total_size': effective_total or written,
            'downloading': False
        })

        status = 'hit' if effective_total is not None and written >= effective_total else 'partial'
        return {'cache_key': cache_key, 'status': status, 'cached_size': written, 'total_size': effective_total}
    finally:
        try:
            latest = cache.get(cache_key)
            if latest and isinstance(latest, dict) and latest.get('downloading'):
                updated = dict(latest)
                updated['downloading'] = False
                _set_cache_info(cache_key, updated)
        except Exception:
            pass

def get_cache_status(cache_key: str, expected_size: Optional[int] = None) -> dict:
    """
    获取缓存状态
    
    Args:
        cache_key: 缓存键
        expected_size: 期望的完整文件大小
    
    Returns:
        包含缓存状态信息的字典:
        - status: 'hit' | 'partial' | 'miss'
        - cached_size: 已缓存大小（字节）
        - progress: 缓存进度 (0-100)
    """
    file_path = FileCache.get_file_path(cache_key)
    
    if not os.path.exists(file_path):
        return {
            'status': 'miss',
            'cached_size': 0,
            'progress': 0
        }
    
    cached_size = os.path.getsize(file_path)
    
    if cached_size == 0:
        return {
            'status': 'miss',
            'cached_size': 0,
            'progress': 0
        }
    
    cache_info = cache.get(cache_key) or FileCache.read_meta(cache_key)
    total_size = expected_size
    if total_size is None and cache_info and isinstance(cache_info, dict):
        total_size = cache_info.get('total_size') or cache_info.get('expected_size')

    if total_size:
        if cached_size >= total_size:
            return {
                'status': 'hit',
                'cached_size': cached_size,
                'progress': 100
            }
        progress = round((cached_size / total_size) * 100, 2)
        return {
            'status': 'partial',
            'cached_size': cached_size,
            'progress': progress
        }

    return {
        'status': 'partial',
        'cached_size': cached_size,
        'progress': 0
    }

def stream_with_continue_cache(url: str, cache_key: str, headers: Optional[dict] = None) -> Response:
    """
    流式传输视频，同时继续下载未完成的缓存
    
    如果缓存文件已存在但不完整，从断点继续下载
    如果缓存文件已完成，直接从缓存返回
    如果缓存文件不存在，边下载边缓存并返回
    """
    file_path = FileCache.get_file_path(cache_key)
    
    default_headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': '*/*',
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
    }
    if headers:
        default_headers.update(headers)
    
    # 检查缓存状态
    cache_info = cache.get(cache_key)
    
    # 检查部分缓存
    cached_size = 0
    total_file_size = None
    is_cache_complete = False
    
    if os.path.exists(file_path):
        cached_size = os.path.getsize(file_path)
        print(f'发现缓存文件: {cache_key}, 已缓存 {cached_size} 字节')
        
        # 从缓存信息中获取总文件大小
        if cache_info and 'total_size' in cache_info:
            total_file_size = cache_info['total_size']
            print(f'从缓存信息获取总文件大小: {total_file_size}')
            
            if total_file_size is not None and cached_size > total_file_size:
                print(f'⚠️  检测到缓存文件大于total_size ({cached_size} > {total_file_size})，将截断修正')
                try:
                    lock = _file_write_locks[file_path]
                    with lock:
                        current_size = os.path.getsize(file_path)
                        if current_size > total_file_size:
                            with open(file_path, 'r+b') as f:
                                f.truncate(total_file_size)
                            cached_size = total_file_size
                            _set_cache_info(cache_key, {
                                'url': url,
                                'content_type': cache_info.get('content_type') if isinstance(cache_info, dict) else None,
                                'size': cached_size,
                                'total_size': total_file_size
                            })
                except Exception:
                    total_file_size = None

            if total_file_size is not None and cached_size >= total_file_size and not cache_info.get('preloaded'):
                # 检查缓存是否完整
                is_cache_complete = True
                print(f'缓存已完整: {cached_size}/{total_file_size}')
    
    # 如果缓存已完成，直接从缓存返回
    if is_cache_complete:
        print(f'缓存完全命中: {cache_key}')
        return stream_cached_video(cache_key, url, total_size=total_file_size)
    
    # 处理客户端 Range 请求
    range_header = request.headers.get('Range')

    cached_content_type = None
    if cache_info and isinstance(cache_info, dict):
        cached_content_type = cache_info.get('content_type')
    if not cached_content_type:
        if 'audio' in cache_key:
            cached_content_type = 'audio/mp4'
        else:
            cached_content_type = 'video/mp4'

    if range_header:
        start, end = _parse_range_header(range_header)
        if start is not None:
            if cached_size == 0 and start > 0:
                return _proxy_range_passthrough(url, default_headers, range_header, fallback_content_type=cached_content_type)

            if cached_size > 0 and start > cached_size:
                state_lock = _download_state_locks[cache_key]
                with state_lock:
                    latest_cache_info = cache.get(cache_key)
                    should_start_background = True
                    if latest_cache_info and isinstance(latest_cache_info, dict) and latest_cache_info.get('downloading'):
                        should_start_background = False
                    if should_start_background:
                        _set_cache_info(cache_key, {
                            'url': url,
                            'content_type': cached_content_type,
                            'size': cached_size,
                            'total_size': total_file_size,
                            'preloaded': True,
                            'downloading': True
                        })

                    def background_download():
                        response = None
                        resume_offset = 0
                        try:
                            lock = _file_write_locks[file_path]
                            with lock:
                                resume_offset = os.path.getsize(file_path) if os.path.exists(file_path) else 0
                                if total_file_size is not None and resume_offset > total_file_size and os.path.exists(file_path):
                                    with open(file_path, 'r+b') as f:
                                        f.truncate(total_file_size)
                                    resume_offset = total_file_size

                            effective_total_size = total_file_size
                            if effective_total_size is None:
                                effective_total_size = _get_total_size_via_head(url, default_headers)
                                if effective_total_size is None:
                                    effective_total_size = _get_total_size_via_range_probe(url, default_headers)

                            if effective_total_size is not None and resume_offset >= effective_total_size:
                                _set_cache_info(cache_key, {
                                    'url': url,
                                    'content_type': cached_content_type,
                                    'size': resume_offset,
                                    'total_size': effective_total_size
                                })
                                return

                            request_headers = default_headers.copy()
                            request_headers['Range'] = f'bytes={resume_offset}-'
                            print(f'🔄 后台从断点继续下载: {resume_offset}')

                            response = session.get(url, headers=request_headers, stream=True, timeout=30, verify=False, allow_redirects=True)
                            if response.status_code == 206:
                                content_type = response.headers.get('Content-Type', cached_content_type)
                                content_range = response.headers.get('Content-Range')
                                calculated_total = _extract_total_size_from_content_range(content_range)
                                if calculated_total is None and response.headers.get('Content-Length'):
                                    calculated_total = int(response.headers['Content-Length']) + resume_offset
                                if calculated_total is not None and resume_offset > calculated_total and os.path.exists(file_path):
                                    with lock:
                                        current_size = os.path.getsize(file_path) if os.path.exists(file_path) else 0
                                        if current_size > calculated_total:
                                            with open(file_path, 'r+b') as f:
                                                f.truncate(calculated_total)
                                            resume_offset = calculated_total

                                total_written = resume_offset
                                with lock:
                                    with open(file_path, 'ab') as f:
                                        for chunk in response.iter_content(chunk_size=65536):
                                            if not chunk:
                                                continue
                                            if calculated_total is not None:
                                                remaining = calculated_total - total_written
                                                if remaining <= 0:
                                                    break
                                                if len(chunk) > remaining:
                                                    chunk = chunk[:remaining]
                                            f.write(chunk)
                                            total_written += len(chunk)
                                if calculated_total is not None and total_written > calculated_total and os.path.exists(file_path):
                                    with lock:
                                        current_size = os.path.getsize(file_path) if os.path.exists(file_path) else 0
                                        if current_size > calculated_total:
                                            with open(file_path, 'r+b') as f:
                                                f.truncate(calculated_total)
                                    total_written = calculated_total

                                _set_cache_info(cache_key, {
                                    'url': url,
                                    'content_type': content_type,
                                    'size': total_written,
                                    'total_size': calculated_total or effective_total_size or total_written
                                })
                            elif response.status_code == 416:
                                total_from_416 = _extract_total_size_from_content_range(response.headers.get('Content-Range'))
                                if total_from_416 is not None and resume_offset > total_from_416 and os.path.exists(file_path):
                                    with lock:
                                        current_size = os.path.getsize(file_path) if os.path.exists(file_path) else 0
                                        if current_size > total_from_416:
                                            with open(file_path, 'r+b') as f:
                                                f.truncate(total_from_416)
                                    resume_offset = total_from_416
                                _set_cache_info(cache_key, {
                                    'url': url,
                                    'content_type': cached_content_type,
                                    'size': resume_offset,
                                    'total_size': total_from_416 or effective_total_size or resume_offset
                                })
                            else:
                                print(f'❌ 后台下载失败: HTTP {response.status_code}')
                        except Exception as e:
                            print(f'❌ 后台下载失败: {str(e)}')
                            import traceback
                            traceback.print_exc()
                        finally:
                            try:
                                latest = cache.get(cache_key)
                                if latest and isinstance(latest, dict) and latest.get('downloading'):
                                    updated = dict(latest)
                                    updated['downloading'] = False
                                    _set_cache_info(cache_key, updated)
                            except Exception:
                                pass
                            try:
                                if response is not None:
                                    response.close()
                            except Exception:
                                pass

                    import threading
                    thread = threading.Thread(target=background_download)
                    thread.daemon = True
                    thread.start()

                return _proxy_range_passthrough(url, default_headers, range_header, fallback_content_type=cached_content_type)

            if cached_size > 0 and start < cached_size and end is not None and end < cached_size:
                if total_file_size is None or total_file_size < cached_size:
                    total_file_size = _get_total_size_via_head(url, default_headers)
                    if total_file_size is None:
                        total_file_size = _get_total_size_via_range_probe(url, default_headers)
                    if total_file_size:
                        if cached_size > total_file_size:
                            try:
                                lock = _file_write_locks[file_path]
                                with lock:
                                    current_size = os.path.getsize(file_path) if os.path.exists(file_path) else 0
                                    if current_size > total_file_size:
                                        print(f'⚠️  检测到缓存文件大于total_size ({current_size} > {total_file_size})，将截断修正')
                                        with open(file_path, 'r+b') as f:
                                            f.truncate(total_file_size)
                                        cached_size = total_file_size
                            except Exception:
                                pass
                        _set_cache_info(cache_key, {
                            'url': url,
                            'content_type': cached_content_type,
                            'size': cached_size,
                            'total_size': total_file_size,
                            'preloaded': True
                        })
                if not total_file_size or total_file_size < cached_size:
                    return _proxy_range_passthrough(url, default_headers, range_header, fallback_content_type=cached_content_type)
                return stream_cached_video(cache_key, url, total_size=total_file_size)
    
    # 需要继续下载
    try:
        if os.path.exists(file_path):
            cached_size = os.path.getsize(file_path)
        else:
            cached_size = 0

        request_headers = default_headers.copy()
        if range_header:
            client_start, client_end = _parse_range_header(range_header)
            if client_start is not None and client_start >= cached_size:
                upstream_range_start = client_start
            else:
                upstream_range_start = cached_size if cached_size > 0 else 0
            upstream_range_end = client_end
            if upstream_range_end is not None:
                request_headers['Range'] = f'bytes={upstream_range_start}-{upstream_range_end}'
            else:
                request_headers['Range'] = f'bytes={upstream_range_start}-'
            print(f'上游 Range 请求: {request_headers["Range"]}')
        elif cached_size > 0:
            request_headers['Range'] = f'bytes={cached_size}-'
            print(f'从断点继续下载: {cached_size}')
        
        print(f'📡 开始请求上游服务器: {url[:80]}...')
        print(f'📡 请求头: {dict(list(request_headers.items())[:5])}...')
        
        response = session.get(url, headers=request_headers, stream=True, timeout=30, verify=False, allow_redirects=True)
        
        print(f'📡 上游响应状态: {response.status_code}')
        print(f'📡 上游响应头: Content-Type={response.headers.get("Content-Type")}, Content-Length={response.headers.get("Content-Length")}')
        
        if response.status_code == 416:
            # Range 不满足，可能文件已完整
            print(f'416 Range Not Satisfiable, 文件可能已完整')
            if os.path.exists(file_path):
                total_from_416 = _extract_total_size_from_content_range(response.headers.get('Content-Range'))
                total_size_for_cache = total_from_416
                if total_size_for_cache is None:
                    total_size_for_cache = _get_total_size_via_head(url, default_headers)
                    if total_size_for_cache is None:
                        total_size_for_cache = _get_total_size_via_range_probe(url, default_headers)
                if total_size_for_cache is not None and cached_size > total_size_for_cache:
                    try:
                        lock = _file_write_locks[file_path]
                        with lock:
                            current_size = os.path.getsize(file_path) if os.path.exists(file_path) else 0
                            if current_size > total_size_for_cache:
                                with open(file_path, 'r+b') as f:
                                    f.truncate(total_size_for_cache)
                        cached_size = min(cached_size, total_size_for_cache)
                    except Exception:
                        pass
                _set_cache_info(cache_key, {
                    'url': url,
                    'content_type': cached_content_type or 'video/mp4',
                    'size': cached_size,
                    'total_size': total_size_for_cache
                })
                return stream_cached_video(cache_key, url, total_size=total_size_for_cache)
        
        if response.status_code not in [200, 206]:
            error_msg = f'HTTP {response.status_code}'
            print(f'❌ 下载失败: {error_msg}')
            print(f'❌ 响应头: {dict(response.headers)}')
            # 如果有部分缓存，仍然尝试返回
            if os.path.exists(file_path) and cached_size > 0:
                print(f'🔄 尝试返回部分缓存: {cached_size} 字节')
                return stream_cached_video(cache_key, url)
            return Response(error_msg, status=response.status_code, mimetype='text/plain')
        
        content_type = response.headers.get('Content-Type') or cached_content_type or 'video/mp4'
        if cached_content_type and content_type == 'application/octet-stream':
            content_type = cached_content_type
        elif content_type == 'application/octet-stream':
            if 'video' in cache_key.lower() or '.m4s' in url.lower():
                content_type = 'video/mp4'
            elif 'audio' in cache_key.lower() or '.m4s' in url.lower():
                content_type = 'audio/mp4'
        content_length = response.headers.get('Content-Length')
        content_range = response.headers.get('Content-Range')
        total_size = _extract_total_size_from_content_range(content_range)
        if total_size is None and content_length and 'Range' in request_headers:
            upstream_start, _ = _parse_range_header(request_headers['Range'])
            if upstream_start is not None:
                total_size = int(content_length) + upstream_start
        if total_size is None and content_length and 'Range' not in request_headers:
            total_size = int(content_length)
        
        print(f'📡 Content-Type 处理: 原始={response.headers.get("Content-Type")}, 缓存={cached_content_type}, 最终={content_type}')

        if total_size is not None and os.path.exists(file_path):
            try:
                lock = _file_write_locks[file_path]
                with lock:
                    current_size = os.path.getsize(file_path)
                    if current_size > total_size:
                        print(f'⚠️  检测到缓存文件大于响应total_size ({current_size} > {total_size})，将截断修正')
                        with open(file_path, 'r+b') as f:
                            f.truncate(total_size)
                        cached_size = total_size
                        _set_cache_info(cache_key, {
                            'url': url,
                            'content_type': content_type,
                            'size': cached_size,
                            'total_size': total_size
                        })
            except Exception:
                pass
        
        print(f'开始流式下载: Content-Length={content_length}, 总大小={total_size}')
        
        def generate():
            try:
                nonlocal cached_size
                total_yielded = 0
                
                print(f'📡 开始生成响应数据...')
                
                # 如果有 Range 请求，只返回请求的范围
                if range_header:
                    start, end = _parse_range_header(range_header)
                    if start is not None:
                        
                        # 先返回已缓存的部分（如果在请求范围内）
                        if start < cached_size:
                            with open(file_path, 'rb') as f:
                                f.seek(start)
                                remaining = min(cached_size - start, end - start + 1 if end else cached_size - start)
                                while remaining > 0:
                                    chunk_size = min(65536, remaining)
                                    chunk = f.read(chunk_size)
                                    if not chunk:
                                        break
                                    remaining -= len(chunk)
                                    yield chunk
                            print(f'已返回缓存部分: {min(cached_size, end if end else cached_size) - start} 字节')
                        
                        # 如果需要继续下载
                        if end is None or end >= cached_size:
                            to_yield_remaining = None
                            if end is not None:
                                already_yielded = max(0, cached_size - start)
                                to_yield_remaining = max(0, (end - start + 1) - already_yielded)
                            
                            desired_append_offset = None
                            if 'Range' in request_headers:
                                upstream_start, _ = _parse_range_header(request_headers['Range'])
                                desired_append_offset = upstream_start
                            
                            total_written = cached_size
                            lock = _file_write_locks[file_path]
                            with lock:
                                current_size = os.path.getsize(file_path) if os.path.exists(file_path) else 0
                                can_append = desired_append_offset is not None and desired_append_offset == current_size
                                total_written = current_size
                                with open(file_path, 'ab') as f:
                                    for chunk in response.iter_content(chunk_size=65536):
                                        if not chunk:
                                            continue
                                        if can_append:
                                            f.write(chunk)
                                            total_written += len(chunk)
                                        if to_yield_remaining is None:
                                            yield chunk
                                        else:
                                            if to_yield_remaining <= 0:
                                                break
                                            piece = chunk[:to_yield_remaining]
                                            if piece:
                                                yield piece
                                                to_yield_remaining -= len(piece)
                                            if to_yield_remaining <= 0:
                                                break
                            
                            print(f'流式下载完成，总大小: {total_written} 字节')
                            
                            if can_append:
                                _set_cache_info(cache_key, {
                                    'url': url,
                                    'content_type': content_type,
                                    'size': total_written,
                                    'total_size': total_size
                                })
                                print(f'✅ 缓存信息已更新: {cache_key}')
                        return
                
                # 没有 Range 请求，返回整个文件
                print(f'📡 无 Range 请求，返回整个文件')
                # 先返回已缓存的部分
                if cached_size > 0:
                    print(f'📡 返回已缓存部分: {cached_size} 字节')
                    with open(file_path, 'rb') as f:
                        while True:
                            chunk = f.read(65536)
                            if not chunk:
                                break
                            total_yielded += len(chunk)
                            yield chunk
                    print(f'✅ 已返回缓存部分: {total_yielded} 字节')
                
                # 继续下载并追加到文件
                total_written = cached_size
                lock = _file_write_locks[file_path]
                with lock:
                    desired_append_offset = None
                    if 'Range' in request_headers:
                        upstream_start, _ = _parse_range_header(request_headers['Range'])
                        desired_append_offset = upstream_start
                    current_size = os.path.getsize(file_path) if os.path.exists(file_path) else 0
                    can_append = desired_append_offset is None or desired_append_offset == current_size
                    total_written = current_size
                    print(f'📡 开始追加下载: can_append={can_append}, current_size={current_size}')
                    with open(file_path, 'ab') as f:
                        for chunk in response.iter_content(chunk_size=65536):
                            if chunk:
                                if can_append:
                                    f.write(chunk)
                                    total_written += len(chunk)
                                total_yielded += len(chunk)
                                yield chunk
                
                print(f'流式下载完成，总大小: {total_written} 字节，已返回: {total_yielded} 字节')
                
                if can_append:
                    _set_cache_info(cache_key, {
                        'url': url,
                        'content_type': content_type,
                        'size': total_written,
                        'total_size': total_size
                    })
                
            except Exception as e:
                print(f'流式下载失败: {str(e)}')
                import traceback
                traceback.print_exc()
            finally:
                try:
                    response.close()
                except Exception:
                    pass
        
        response_headers = {
            'Content-Type': content_type,
            'Accept-Ranges': 'bytes',
            'Cache-Control': 'public, max-age=3600'
        }
        
        # 如果有 Range 请求，返回 206 状态码和 Content-Range
        if range_header:
            start, end = _parse_range_header(range_header)
            if start is not None:
                if end is None and total_size:
                    end = total_size - 1
                if end is not None and total_size:
                    response_headers['Content-Range'] = f'bytes {start}-{end}/{total_size}'
                    response_headers['Content-Length'] = str(end - start + 1)
                    return Response(generate(), status=206, mimetype=content_type, headers=response_headers)
                if end is not None:
                    response_headers['Content-Length'] = str(end - start + 1)
                    return Response(generate(), status=206, mimetype=content_type, headers=response_headers)
                if response.headers.get('Content-Range'):
                    response_headers['Content-Range'] = response.headers.get('Content-Range')
                if response.headers.get('Content-Length'):
                    response_headers['Content-Length'] = response.headers.get('Content-Length')
                return Response(generate(), status=206, mimetype=content_type, headers=response_headers)
        
        if total_size:
            response_headers['Content-Length'] = str(total_size)
        
        return Response(
            generate(),
            mimetype=content_type,
            headers=response_headers
        )
        
    except requests.RequestException as e:
        error_msg = f'请求失败: {str(e)}'
        print(f'流式下载失败: {error_msg}')
        # 如果有部分缓存，仍然尝试返回
        if os.path.exists(file_path) and cached_size > 0:
            return stream_cached_video(cache_key, url)
        return Response(error_msg, status=500, mimetype='text/plain')
