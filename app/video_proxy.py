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
    
    # 使用 total_size 作为完整文件大小
    # 如果仍然为 None，使用当前文件大小（表示缓存可能已完整）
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
                    'Content-Range': f'bytes {start}-{end}/{total_file_size}',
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
    
    # 如果没有期望大小，检查内存缓存中是否有完成标记
    cache_info = cache.get(cache_key)
    if cache_info and not cache_info.get('preloaded'):
        # 如果有缓存信息且不是预加载的，认为已完成
        return {
            'status': 'hit',
            'cached_size': cached_size,
            'progress': 100
        }
    
    if expected_size:
        if cached_size >= expected_size:
            return {
                'status': 'hit',
                'cached_size': cached_size,
                'progress': 100
            }
        else:
            progress = round((cached_size / expected_size) * 100, 2)
            return {
                'status': 'partial',
                'cached_size': cached_size,
                'progress': progress
            }
    
    # 没有期望大小且是预加载的，认为是部分缓存
    return {
        'status': 'partial',
        'cached_size': cached_size,
        'progress': 0  # 无法计算进度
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
            
            # 检查缓存是否完整
            if cached_size >= total_file_size and not cache_info.get('preloaded'):
                is_cache_complete = True
                print(f'缓存已完整: {cached_size}/{total_file_size}')
    
    # 如果缓存已完成，直接从缓存返回
    if is_cache_complete:
        print(f'缓存完全命中: {cache_key}')
        return stream_cached_video(cache_key, url, total_size=total_file_size)
    
    # 处理客户端 Range 请求
    range_header = request.headers.get('Range')
    
    if range_header:
        # 解析客户端请求的范围
        import re
        match = re.search(r'bytes=(\d+)-(\d*)', range_header)
        if match:
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else None
            
            # 如果请求的开始位置在已缓存范围内
            if start < cached_size:
                # 先获取完整文件大小（如果还没有）
                if total_file_size is None:
                    try:
                        # 使用 HEAD 请求获取文件大小，允许重定向
                        head_response = session.head(url, headers=default_headers, timeout=30, verify=False, allow_redirects=True)
                        
                        if head_response.history:
                            print(f'HEAD 请求被重定向，最终URL: {head_response.url}')
                        
                        if 'Content-Length' in head_response.headers:
                            total_file_size = int(head_response.headers['Content-Length'])
                            print(f'获取到完整文件大小: {total_file_size} 字节')
                            
                            # 保存到缓存信息
                            cache.set(cache_key, {
                                'url': url,
                                'content_type': 'video/mp4',
                                'size': cached_size,
                                'total_size': total_file_size,
                                'preloaded': True
                            })
                        else:
                            print(f'HEAD 响应中没有 Content-Length，响应头: {dict(head_response.headers)}')
                    except Exception as e:
                        print(f'获取文件大小失败: {str(e)}')
                
                # 检查缓存是否不完整
                is_partial = total_file_size is None or cached_size < total_file_size
                
                # 如果缓存不完整，启动后台下载
                if is_partial:
                    print(f'缓存不完整 ({cached_size}/{total_file_size or "未知"}), 启动后台下载')
                    
                    # 启动后台下载任务
                    def background_download():
                        try:
                            request_headers = default_headers.copy()
                            request_headers['Range'] = f'bytes={cached_size}-'
                            print(f'🔄 后台从断点继续下载: {cached_size}')
                            
                            response = session.get(url, headers=request_headers, stream=True, timeout=30, verify=False)
                            
                            if response.status_code == 206:
                                content_type = response.headers.get('Content-Type', 'video/mp4')
                                content_length = response.headers.get('Content-Length')
                                
                                # 计算总文件大小
                                calculated_total = None
                                if content_length:
                                    calculated_total = int(content_length) + cached_size
                                    print(f'📊 从响应头计算完整文件大小: {calculated_total} 字节')
                                
                                total_written = cached_size
                                with open(file_path, 'ab') as f:
                                    for chunk in response.iter_content(chunk_size=65536):
                                        if chunk:
                                            f.write(chunk)
                                            total_written += len(chunk)
                                            
                                            # 每下载10MB打印一次进度
                                            if total_written % 10485760 < 65536:
                                                progress = (total_written / calculated_total * 100) if calculated_total else 0
                                                print(f'📥 后台下载进度: {total_written}/{calculated_total or "未知"} ({progress:.1f}%)')
                                
                                print(f'✅ 后台下载完成，总大小: {total_written} 字节')
                                
                                # 更新缓存信息，标记为完整
                                cache.set(cache_key, {
                                    'url': url,
                                    'content_type': content_type,
                                    'size': total_written,
                                    'total_size': calculated_total or total_written
                                })
                            elif response.status_code == 416:
                                print(f'✅ 后台下载：文件已完整 (416 Range Not Satisfiable)')
                                # 标记为完整
                                cache.set(cache_key, {
                                    'url': url,
                                    'content_type': 'video/mp4',
                                    'size': cached_size,
                                    'total_size': cached_size
                                })
                            else:
                                print(f'❌ 后台下载失败: HTTP {response.status_code}')
                        except Exception as e:
                            print(f'❌ 后台下载失败: {str(e)}')
                            import traceback
                            traceback.print_exc()
                    
                    # 在后台线程中继续下载
                    import threading
                    thread = threading.Thread(target=background_download)
                    thread.daemon = True
                    thread.start()
                
                # 从缓存返回
                print(f'📤 Range 请求 {start}-{end}, 已缓存 {cached_size}, 从缓存返回')
                return stream_cached_video(cache_key, url, total_size=total_file_size)
    
    # 需要继续下载
    try:
        # 如果有部分缓存，从断点继续
        request_headers = default_headers.copy()
        if cached_size > 0:
            request_headers['Range'] = f'bytes={cached_size}-'
            print(f'从断点继续下载: {cached_size}')
        
        response = session.get(url, headers=request_headers, stream=True, timeout=30, verify=False)
        
        if response.status_code == 416:
            # Range 不满足，可能文件已完整
            print(f'416 Range Not Satisfiable, 文件可能已完整')
            if os.path.exists(file_path):
                cache.set(cache_key, {
                    'url': url,
                    'content_type': 'video/mp4',
                    'size': cached_size
                })
                return stream_cached_video(cache_key, url)
        
        if response.status_code not in [200, 206]:
            error_msg = f'HTTP {response.status_code}'
            print(f'下载失败: {error_msg}')
            # 如果有部分缓存，仍然尝试返回
            if os.path.exists(file_path) and cached_size > 0:
                return stream_cached_video(cache_key, url)
            return Response(error_msg, status=response.status_code, mimetype='text/plain')
        
        content_type = response.headers.get('Content-Type', 'video/mp4')
        content_length = response.headers.get('Content-Length')
        total_size = int(content_length) + cached_size if content_length else None
        
        print(f'开始流式下载: Content-Length={content_length}, 总大小={total_size}')
        
        def generate():
            try:
                nonlocal cached_size
                
                # 如果有 Range 请求，只返回请求的范围
                if range_header:
                    import re
                    match = re.search(r'bytes=(\d+)-(\d*)', range_header)
                    if match:
                        start = int(match.group(1))
                        end = int(match.group(2)) if match.group(2) else None
                        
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
                            # 继续下载并追加到文件
                            total_written = cached_size
                            with open(file_path, 'ab') as f:
                                for chunk in response.iter_content(chunk_size=65536):
                                    if chunk:
                                        f.write(chunk)
                                        total_written += len(chunk)
                                        yield chunk
                            
                            print(f'流式下载完成，总大小: {total_written} 字节')
                            
                            cache.set(cache_key, {
                                'url': url,
                                'content_type': content_type,
                                'size': total_written
                            })
                        return
                
                # 没有 Range 请求，返回整个文件
                # 先返回已缓存的部分
                if cached_size > 0:
                    with open(file_path, 'rb') as f:
                        while True:
                            chunk = f.read(65536)
                            if not chunk:
                                break
                            yield chunk
                    print(f'已返回缓存部分: {cached_size} 字节')
                
                # 继续下载并追加到文件
                total_written = cached_size
                with open(file_path, 'ab') as f:
                    for chunk in response.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
                            total_written += len(chunk)
                            yield chunk
                
                print(f'流式下载完成，总大小: {total_written} 字节')
                
                cache.set(cache_key, {
                    'url': url,
                    'content_type': content_type,
                    'size': total_written
                })
                
            except Exception as e:
                print(f'流式下载失败: {str(e)}')
                import traceback
                traceback.print_exc()
        
        response_headers = {
            'Content-Type': content_type,
            'Accept-Ranges': 'bytes',
            'Cache-Control': 'public, max-age=3600'
        }
        
        # 如果有 Range 请求，返回 206 状态码和 Content-Range
        if range_header:
            import re
            match = re.search(r'bytes=(\d+)-(\d*)', range_header)
            if match:
                start = int(match.group(1))
                end = int(match.group(2)) if match.group(2) else (total_size - 1 if total_size else None)
                if end is not None:
                    response_headers['Content-Range'] = f'bytes {start}-{end}/{total_size if total_size else "*"}'
                    response_headers['Content-Length'] = str(end - start + 1)
                    return Response(
                        generate(),
                        status=206,
                        mimetype=content_type,
                        headers=response_headers
                    )
        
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

