from flask import Flask, request, jsonify, Response, send_from_directory
from flask_cors import CORS
import os
import sys
import hashlib

sys.path.insert(0, os.path.dirname(__file__))

from app.cache_manager import cache, FileCache
from app.video_proxy import proxy_and_cache_video, preload_video, stream_cached_video, get_cache_status, stream_with_continue_cache, download_to_completion
from app.bilibili import extract_bilibili_video_id, get_bilibili_video_url, get_best_bilibili_streams
from app.coursera import get_coursera_video_info, get_coursera_video_url
from app.youtube import get_youtube_video_info, get_youtube_video_url
from app.auth import init_auth, register_bilibili_routes, register_coursera_routes, register_youtube_routes
import config

app = Flask(__name__)
CORS(app)

init_auth()
register_bilibili_routes(app)
register_coursera_routes(app)
register_youtube_routes(app)

@app.route('/')
def index():
    return send_from_directory('public', 'index.html')

@app.route('/<path:filename>')
def serve_static(filename):
    return send_from_directory('public', filename)

def safe_base64(url: str) -> str:
    return hashlib.md5(url.encode()).hexdigest()

def _merge_cache_info(cache_key: str, updates: dict) -> None:
    existing = cache.get(cache_key)
    if existing and isinstance(existing, dict):
        merged = dict(existing)
        merged.update(updates)
        cache.set(cache_key, merged)
    else:
        cache.set(cache_key, updates)

@app.route('/proxy', methods=['GET'])
def proxy():
    url = request.args.get('url')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        cache_key = f'video_{safe_base64(url)}'
        
        if cache.has(cache_key):
            print(f'缓存命中: {url}')
            return stream_cached_video(cache_key, url)
        
        print(f'开始代理: {url}')
        return proxy_and_cache_video(url, cache_key)
    except Exception as e:
        print(f'代理失败: {str(e)}')
        return jsonify({'error': f'视频代理失败: {str(e)}'}), 500

@app.route('/preload', methods=['POST'])
def preload():
    data = request.get_json()
    url = data.get('url')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        cache_key = f'video_{safe_base64(url)}'
        
        if cache.has(cache_key):
            return jsonify({'success': True, 'message': '视频已缓存'})
        
        print(f'开始预加载: {url}')
        preload_video(url, cache_key)
        
        return jsonify({'success': True, 'message': '视频预加载完成'})
    except Exception as e:
        print(f'预加载失败: {str(e)}')
        return jsonify({'error': f'预加载失败: {str(e)}'}), 500

@app.route('/bilibili/info', methods=['GET'])
def bilibili_info():
    url = request.args.get('url')
    cookie = request.args.get('cookie')
    qn = request.args.get('qn')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    print(f'收到Bilibili视频信息请求: URL={url}, qn={qn or "default"}, hasCookie={bool(cookie)}')
    
    try:
        video_id = extract_bilibili_video_id(url, cookie, retry_count=3)
        if not video_id or not video_id.get('aid') or not video_id.get('cid'):
            print(f'无法提取Bilibili视频ID: {url}')
            return jsonify({'error': '无法提取Bilibili视频ID'}), 400
        
        video_data = get_bilibili_video_url(url, cookie, qn, retry_count=3, prefer_hevc=False)
        if not video_data:
            print(f'无法获取Bilibili视频信息: {url}')
            return jsonify({'error': '无法获取Bilibili视频信息'}), 400
        
        print(f'获取Bilibili视频信息: {url}, type={video_data.get("type")}')
        
        protocol = request.scheme
        host = request.host
        dynamic_api_base = f'{protocol}://{host}'
        
        quality = qn or '127'
        
        if video_data.get('type') == 'dash' and video_data.get('videoInfo'):
            v_info = video_data['videoInfo']
            video_spec = f"{v_info['width']}x{v_info['height']}_{v_info['codecid']}_{round(v_info['bandwidth'] / 1000)}kbps"
            video_cache_key = f"{video_id['aid']}_{video_id['cid']}_video_{video_spec}"
            
            if video_data.get('audioInfo'):
                a_info = video_data['audioInfo']
                audio_spec = f"{a_info['codecid']}_{round(a_info['bandwidth'] / 1000)}kbps"
                audio_cache_key = f"{video_id['aid']}_{video_id['cid']}_audio_{audio_spec}"
            else:
                audio_cache_key = f"{video_id['aid']}_{video_id['cid']}_audio_default"
        else:
            video_cache_key = f"{video_id['aid']}_{video_id['cid']}_video_{quality}"
            audio_cache_key = f"{video_id['aid']}_{video_id['cid']}_audio_default"
        
        from urllib.parse import quote
        proxy_video_url = f"{dynamic_api_base}/bilibili/video-proxy?cacheKey={video_cache_key}&url={quote(video_data['videoUrl'], safe='')}&bvid={video_id.get('bvid', '')}" if video_data.get('videoUrl') else None
        proxy_audio_url = f"{dynamic_api_base}/bilibili/audio-proxy?cacheKey={audio_cache_key}&url={quote(video_data['audioUrl'], safe='')}&bvid={video_id.get('bvid', '')}" if video_data.get('audioUrl') else None
        
        print(f'动态API_BASE: {dynamic_api_base}')
        print(f'视频缓存键: {video_cache_key}')
        print(f'音频缓存键: {audio_cache_key}')
        print(f'代理视频URL: {proxy_video_url[:100] + "..." if proxy_video_url else "null"}')
        print(f'代理音频URL: {proxy_audio_url[:100] + "..." if proxy_audio_url else "null"}')
        
        # 保存视频元数据到缓存
        import threading
        def save_metadata():
            try:
                # 为视频缓存保存元数据
                if video_cache_key:
                    existing_video_cache = cache.get(video_cache_key)
                    video_meta = {
                        'url': video_data.get('videoUrl'),
                        'title': video_id.get('title'),
                        'pic': video_id.get('pic'),
                        'thumbnail': video_id.get('pic'),
                        'duration': video_id.get('duration'),
                        'bvid': video_id.get('bvid'),
                        'aid': video_id.get('aid'),
                        'cid': video_id.get('cid')
                    }
                    if existing_video_cache and isinstance(existing_video_cache, dict):
                        video_meta.update(existing_video_cache)
                    cache.set(video_cache_key, video_meta)
                    print(f'已保存视频元数据: {video_cache_key}')
                
                # 为音频缓存保存元数据
                if audio_cache_key:
                    existing_audio_cache = cache.get(audio_cache_key)
                    audio_meta = {
                        'url': video_data.get('audioUrl'),
                        'title': video_id.get('title'),
                        'pic': video_id.get('pic'),
                        'thumbnail': video_id.get('pic'),
                        'duration': video_id.get('duration'),
                        'bvid': video_id.get('bvid'),
                        'aid': video_id.get('aid'),
                        'cid': video_id.get('cid')
                    }
                    if existing_audio_cache and isinstance(existing_audio_cache, dict):
                        audio_meta.update(existing_audio_cache)
                    cache.set(audio_cache_key, audio_meta)
                    print(f'已保存音频元数据: {audio_cache_key}')
            except Exception as e:
                print(f'保存元数据失败: {str(e)}')
        
        thread = threading.Thread(target=save_metadata)
        thread.daemon = True
        thread.start()
        
        return jsonify({
            'success': True,
            'type': video_data.get('type'),
            'bvid': video_id.get('bvid', ''),
            'aid': video_id.get('aid', ''),
            'cid': video_id.get('cid', ''),
            'videoUrl': proxy_video_url,
            'audioUrl': proxy_audio_url,
            'videoInfo': video_data.get('videoInfo'),
            'audioInfo': video_data.get('audioInfo')
        })
    except Exception as e:
        print(f'获取Bilibili视频信息失败: {str(e)}')
        import traceback
        traceback.print_exc()
        return jsonify({'error': f'获取Bilibili视频信息失败: {str(e)}'}), 500

@app.route('/bilibili/video-proxy', methods=['GET'])
def bilibili_video_proxy():
    url = request.args.get('url')
    cache_key = request.args.get('cacheKey')
    bvid = request.args.get('bvid')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    effective_cache_key = cache_key or f'bilibili_video_{safe_base64(url)}'
    
    # 获取保存的 SESSDATA
    sessdata = cache.get('bilibili_sessdata')
    
    try:
        print(f'开始代理Bilibili视频流: {effective_cache_key}')
        print(f'使用SESSDATA: {bool(sessdata)}')
        
        # 如果有 bvid，获取视频信息并保存元数据
        if bvid:
            import threading
            def save_video_metadata():
                try:
                    video_id_info = extract_bilibili_video_id(f'https://www.bilibili.com/video/{bvid}', sessdata, retry_count=1)
                    if video_id_info:
                        existing_cache = cache.get(effective_cache_key)
                        video_meta = {
                            'url': url,
                            'title': video_id_info.get('title'),
                            'pic': video_id_info.get('pic'),
                            'thumbnail': video_id_info.get('pic'),
                            'duration': video_id_info.get('duration'),
                            'bvid': video_id_info.get('bvid'),
                            'aid': video_id_info.get('aid'),
                            'cid': video_id_info.get('cid')
                        }
                        if existing_cache and isinstance(existing_cache, dict):
                            video_meta.update(existing_cache)
                        cache.set(effective_cache_key, video_meta)
                        print(f'已保存视频元数据: {effective_cache_key}')
                except Exception as e:
                    print(f'保存视频元数据失败: {str(e)}')
            
            thread = threading.Thread(target=save_video_metadata)
            thread.daemon = True
            thread.start()
        
        headers = {
            'Referer': 'https://www.bilibili.com',
            'Origin': 'https://www.bilibili.com',
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }
        if sessdata:
            headers['Cookie'] = f'SESSDATA={sessdata}'
        
        return stream_with_continue_cache(url, effective_cache_key, headers)
    except Exception as e:
        print(f'代理Bilibili视频流失败: {str(e)}')
        return jsonify({'error': f'代理Bilibili视频流失败: {str(e)}'}), 500

@app.route('/bilibili/audio-proxy', methods=['GET'])
def bilibili_audio_proxy():
    url = request.args.get('url')
    cache_key = request.args.get('cacheKey')
    bvid = request.args.get('bvid')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    effective_cache_key = cache_key or f'bilibili_audio_{safe_base64(url)}'
    
    # 获取保存的 SESSDATA
    sessdata = cache.get('bilibili_sessdata')
    
    try:
        print(f'开始代理Bilibili音频流: {effective_cache_key}')
        print(f'使用SESSDATA: {bool(sessdata)}')
        
        # 如果有 bvid，获取视频信息并保存元数据
        if bvid:
            import threading
            def save_audio_metadata():
                try:
                    video_id_info = extract_bilibili_video_id(f'https://www.bilibili.com/video/{bvid}', sessdata, retry_count=1)
                    if video_id_info:
                        existing_cache = cache.get(effective_cache_key)
                        audio_meta = {
                            'url': url,
                            'title': video_id_info.get('title'),
                            'pic': video_id_info.get('pic'),
                            'thumbnail': video_id_info.get('pic'),
                            'duration': video_id_info.get('duration'),
                            'bvid': video_id_info.get('bvid'),
                            'aid': video_id_info.get('aid'),
                            'cid': video_id_info.get('cid')
                        }
                        if existing_cache and isinstance(existing_cache, dict):
                            audio_meta.update(existing_cache)
                        cache.set(effective_cache_key, audio_meta)
                        print(f'已保存音频元数据: {effective_cache_key}')
                except Exception as e:
                    print(f'保存音频元数据失败: {str(e)}')
            
            thread = threading.Thread(target=save_audio_metadata)
            thread.daemon = True
            thread.start()
        
        headers = {
            'Referer': 'https://www.bilibili.com',
            'Origin': 'https://www.bilibili.com',
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }
        if sessdata:
            headers['Cookie'] = f'SESSDATA={sessdata}'
        
        return stream_with_continue_cache(url, effective_cache_key, headers)
    except Exception as e:
        print(f'代理Bilibili音频流失败: {str(e)}')
        return jsonify({'error': f'代理Bilibili音频流失败: {str(e)}'}), 500

@app.route('/bilibili/proxy', methods=['GET'])
def bilibili_proxy():
    url = request.args.get('url')
    cookie = request.args.get('cookie')
    qn = request.args.get('qn')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        video_url_data = get_bilibili_video_url(url, cookie, qn, prefer_hevc=False)
        if not video_url_data:
            return jsonify({'error': '无法获取Bilibili视频URL'}), 400
        
        if video_url_data.get('type') == 'dash':
            return jsonify({
                'error': 'DASH格式视频需要使用 /bilibili/info 端点获取视频和音频URL',
                'type': 'dash',
                'videoUrl': video_url_data.get('videoUrl'),
                'audioUrl': video_url_data.get('audioUrl')
            }), 400
        
        cache_key = f'bilibili_{safe_base64(url)}_{qn or "default"}'
        
        if cache.has(cache_key):
            print(f'缓存命中: {url}')
            return stream_cached_video(cache_key, video_url_data['videoUrl'])
        
        print(f'开始代理Bilibili视频: {url}')
        headers = {'Referer': 'https://www.bilibili.com', 'Origin': 'https://www.bilibili.com'}
        if cookie:
            headers['Cookie'] = cookie
        return proxy_and_cache_video(video_url_data['videoUrl'], cache_key, headers)
    except Exception as e:
        print(f'Bilibili代理失败: {str(e)}')
        return jsonify({'error': f'Bilibili视频代理失败: {str(e)}'}), 500

@app.route('/bilibili/preload', methods=['POST'])
def bilibili_preload():
    data = request.get_json()
    url = data.get('url')
    cookie = data.get('cookie')
    qn = data.get('qn')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        cache_key = f'bilibili_{safe_base64(url)}_{qn or "default"}'
        
        if cache.has(cache_key):
            return jsonify({'success': True, 'message': 'Bilibili视频已缓存'})
        
        print(f'开始预加载Bilibili视频: {url}')
        video_data = get_bilibili_video_url(url, cookie, qn, prefer_hevc=False)
        
        if not video_data:
            return jsonify({'error': '无法获取Bilibili视频URL'}), 400
        
        if video_data.get('type') == 'dash':
            video_cache_key = f'bilibili_video_{safe_base64(video_data["videoUrl"])}'
            audio_cache_key = f'bilibili_audio_{safe_base64(video_data["audioUrl"])}'
            
            if video_data.get('videoUrl') and not cache.has(video_cache_key):
                print('预加载DASH视频流')
                headers = {'Referer': 'https://www.bilibili.com', 'Origin': 'https://www.bilibili.com'}
                if cookie:
                    headers['Cookie'] = cookie
                preload_video(video_data['videoUrl'], video_cache_key, headers)
            
            if video_data.get('audioUrl') and not cache.has(audio_cache_key):
                print('预加载DASH音频流')
                headers = {'Referer': 'https://www.bilibili.com', 'Origin': 'https://www.bilibili.com'}
                if cookie:
                    headers['Cookie'] = cookie
                preload_video(video_data['audioUrl'], audio_cache_key, headers)
            
            cache.set(cache_key, {
                'type': 'dash',
                'videoCacheKey': video_cache_key,
                'audioCacheKey': audio_cache_key
            })
        else:
            headers = {'Referer': 'https://www.bilibili.com', 'Origin': 'https://www.bilibili.com'}
            if cookie:
                headers['Cookie'] = cookie
            preload_video(video_data['videoUrl'], cache_key, headers)
        
        return jsonify({'success': True, 'message': 'Bilibili视频预加载完成'})
    except Exception as e:
        print(f'Bilibili预加载失败: {str(e)}')
        return jsonify({'error': f'Bilibili预加载失败: {str(e)}'}), 500

@app.route('/coursera/info', methods=['GET'])
def coursera_info():
    course_slug = request.args.get('courseSlug')
    
    if not course_slug:
        return jsonify({'error': '缺少courseSlug参数'}), 400
    
    try:
        cauth = cache.get('coursera_cauth')
        if not cauth:
            return jsonify({'error': '未设置Coursera CAUTH，请先登录'}), 401
        
        course_info = get_coursera_video_info(course_slug)
        if not course_info:
            return jsonify({'error': '无法获取Coursera课程信息'}), 400
        
        return jsonify({
            'success': True,
            'data': course_info
        })
    except Exception as e:
        print(f'获取Coursera课程信息失败: {str(e)}')
        return jsonify({'error': f'获取课程信息失败: {str(e)}'}), 500

@app.route('/coursera/video', methods=['GET'])
def coursera_video():
    course_id = request.args.get('courseId')
    item_id = request.args.get('itemId')
    
    if not course_id or not item_id:
        return jsonify({'error': '缺少courseId或itemId参数'}), 400
    
    try:
        cauth = cache.get('coursera_cauth')
        if not cauth:
            return jsonify({'error': '未设置Coursera CAUTH，请先登录'}), 401
        
        video_url = get_coursera_video_url(item_id, item_id)
        if not video_url:
            return jsonify({'error': '无法获取Coursera视频URL'}), 400
        
        return jsonify({
            'success': True,
            'data': {
                'videoUrl': video_url
            }
        })
    except Exception as e:
        print(f'获取Coursera视频失败: {str(e)}')
        return jsonify({'error': f'获取视频失败: {str(e)}'}), 500

@app.route('/coursera/proxy', methods=['GET'])
def coursera_proxy():
    url = request.args.get('url')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        cauth = cache.get('coursera_cauth')
        if not cauth:
            return jsonify({'error': '未设置Coursera CAUTH，请先登录'}), 401
        
        cache_key = f'coursera_{safe_base64(url)}'
        
        if cache.has(cache_key):
            print(f'使用缓存: {url}')
            return stream_cached_video(cache_key, url)
        
        print(f'开始代理: {url}')
        headers = {'Cookie': f'CAUTH={cauth}'}
        return proxy_and_cache_video(url, cache_key, headers)
    except Exception as e:
        print(f'代理失败: {str(e)}')
        return jsonify({'error': f'Coursera代理失败: {str(e)}'}), 500

@app.route('/youtube/info', methods=['GET'])
def youtube_info():
    url = request.args.get('url')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        video_info = get_youtube_video_info(url)
        if not video_info:
            return jsonify({'error': '无法获取YouTube视频信息'}), 400
        
        return jsonify({
            'success': True,
            'data': video_info
        })
    except Exception as e:
        print(f'获取YouTube视频信息失败: {str(e)}')
        return jsonify({'error': f'获取视频信息失败: {str(e)}'}), 500

@app.route('/youtube/video', methods=['GET'])
def youtube_video():
    url = request.args.get('url')
    quality = request.args.get('quality', 'best')
    format_id = request.args.get('format_id')
    prefer_codec = request.args.get('prefer_codec')  # avc1, vp9, av01
    prefer_ext = request.args.get('prefer_ext')  # mp4, webm
    audio_quality = request.args.get('audio_quality', 'best')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        video_url_data = get_youtube_video_url(
            url, 
            quality=quality,
            format_id=format_id,
            prefer_codec=prefer_codec,
            prefer_ext=prefer_ext,
            audio_quality=audio_quality
        )
        if not video_url_data:
            return jsonify({'error': '无法获取YouTube视频URL'}), 400
        
        return jsonify({
            'success': True,
            'data': video_url_data
        })
    except Exception as e:
        print(f'获取YouTube视频URL失败: {str(e)}')
        return jsonify({'error': f'获取视频URL失败: {str(e)}'}), 500

@app.route('/youtube/proxy', methods=['GET'])
def youtube_proxy():
    url = request.args.get('url')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        cache_key = f'youtube_{safe_base64(url)}'
        
        if cache.has(cache_key):
            print(f'使用缓存: {url}')
            return stream_cached_video(cache_key, url)
        
        print(f'开始代理: {url}')
        headers = {'Referer': 'https://www.youtube.com', 'Origin': 'https://www.youtube.com'}
        cookie = cache.get('youtube_cookie')
        if cookie:
            headers['Cookie'] = cookie
        return proxy_and_cache_video(url, cache_key, headers)
    except Exception as e:
        print(f'代理失败: {str(e)}')
        return jsonify({'error': f'YouTube代理失败: {str(e)}'}), 500

@app.route('/api/youtube/proxy', methods=['GET'])
def api_youtube_proxy():
    video_id = request.args.get('video_id')
    format_id = request.args.get('format_id')
    quality = request.args.get('quality', 'best')
    prefer_codec = request.args.get('prefer_codec')
    prefer_ext = request.args.get('prefer_ext')
    audio_quality = request.args.get('audio_quality', 'best')
    
    if not video_id:
        return jsonify({'error': '缺少video_id参数'}), 400
    
    url = f'https://www.youtube.com/watch?v={video_id}'
    
    try:
        video_url_data = get_youtube_video_url(
            url,
            quality=quality,
            format_id=format_id,
            prefer_codec=prefer_codec,
            prefer_ext=prefer_ext,
            audio_quality=audio_quality
        )
        
        if not video_url_data:
            return jsonify({'error': '无法获取YouTube视频URL'}), 400
        
        video_url = video_url_data.get('videoUrl')
        audio_url = video_url_data.get('audioUrl')
        
        if video_url:
            cache_key = f'youtube_{safe_base64(video_url)}'
            
            if cache.has(cache_key):
                print(f'使用缓存: {video_url}')
                return stream_cached_video(cache_key, video_url)
            
            print(f'开始代理: {video_url}')
            headers = {'Referer': 'https://www.youtube.com', 'Origin': 'https://www.youtube.com'}
            cookie = cache.get('youtube_cookie')
            if cookie:
                headers['Cookie'] = cookie
            return proxy_and_cache_video(video_url, cache_key, headers)
        else:
            return jsonify({'error': '无法获取视频URL'}), 400
    except Exception as e:
        print(f'代理失败: {str(e)}')
        return jsonify({'error': f'YouTube代理失败: {str(e)}'}), 500

@app.route('/api/youtube/preload', methods=['POST'])
def api_youtube_preload():
    video_id = request.args.get('video_id')
    
    if not video_id:
        return jsonify({'error': '缺少video_id参数'}), 400
    
    url = f'https://www.youtube.com/watch?v={video_id}'
    
    try:
        video_url_data = get_youtube_video_url(url)
        if not video_url_data:
            return jsonify({'success': False, 'error': '无法获取YouTube视频URL'})
        
        video_url = video_url_data.get('videoUrl')
        audio_url = video_url_data.get('audioUrl')
        
        if video_url:
            cache_key = f'youtube_{safe_base64(video_url)}'
            
            if cache.has(cache_key):
                return jsonify({'success': True, 'message': '视频已缓存', 'cached': True})
            
            print(f'开始预加载: {video_url}')
            headers = {'Referer': 'https://www.youtube.com', 'Origin': 'https://www.youtube.com'}
            cookie = cache.get('youtube_cookie')
            if cookie:
                headers['Cookie'] = cookie
            
            preload_video(video_url, cache_key, headers)
            
            if audio_url:
                audio_cache_key = f'youtube_{safe_base64(audio_url)}'
                preload_video(audio_url, audio_cache_key, headers)
            
            return jsonify({'success': True, 'message': '预加载成功'})
        else:
            return jsonify({'success': False, 'error': '无法获取视频URL'})
    except Exception as e:
        print(f'预加载失败: {str(e)}')
        return jsonify({'success': False, 'error': f'预加载失败: {str(e)}'})

@app.route('/api/youtube/formats', methods=['GET'])
def api_youtube_formats():
    video_id = request.args.get('video_id')
    
    if not video_id:
        return jsonify({'error': '缺少video_id参数'}), 400
    
    url = f'https://www.youtube.com/watch?v={video_id}'
    
    try:
        video_info = get_youtube_video_info(url)
        if not video_info:
            return jsonify({'success': False, 'error': '无法获取YouTube视频信息'})
        
        video_formats = video_info.get('video_formats', [])
        audio_formats = video_info.get('audio_formats', [])
        
        # 按分辨率分组视频格式
        quality_groups = {}
        for fmt in video_formats:
            height = fmt.get('height')
            if not height:
                continue
            quality_key = f'{height}p'
            if quality_key not in quality_groups:
                quality_groups[quality_key] = []
            quality_groups[quality_key].append({
                'format_id': fmt.get('format_id'),
                'ext': fmt.get('ext'),
                'vcodec': fmt.get('vcodec'),
                'acodec': fmt.get('acodec'),
                'fps': fmt.get('fps'),
                'filesize': fmt.get('filesize'),
                'tbr': fmt.get('tbr'),
                'has_audio': fmt.get('acodec') and fmt.get('acodec') != 'none',
            })
        
        # 排序质量组
        sorted_qualities = sorted(quality_groups.keys(), key=lambda x: int(x[:-1]), reverse=True)
        
        return jsonify({
            'success': True,
            'title': video_info.get('title'),
            'duration': video_info.get('duration'),
            'thumbnail': video_info.get('thumbnail'),
            'qualities': sorted_qualities,
            'quality_groups': {q: quality_groups[q] for q in sorted_qualities},
            'video_formats': video_formats,
            'audio_formats': audio_formats,
        })
    except Exception as e:
        print(f'获取视频格式失败: {str(e)}')
        return jsonify({'success': False, 'error': f'获取视频格式失败: {str(e)}'})

@app.route('/api/cache/status', methods=['GET'])
def cache_status():
    cache_key = request.args.get('cacheKey')
    if cache_key:
        cache_info = cache.get(cache_key)
        expected_size = None
        if cache_info and isinstance(cache_info, dict):
            expected_size = cache_info.get('total_size') or cache_info.get('expected_size')

        status = get_cache_status(cache_key, expected_size)
        total_size = None
        content_type = None
        if cache_info and isinstance(cache_info, dict):
            total_size = cache_info.get('total_size')
            content_type = cache_info.get('content_type')

        return jsonify({
            'cacheKey': cache_key,
            'status': status.get('status'),
            'cached_size': status.get('cached_size'),
            'progress': status.get('progress'),
            'total_size': total_size,
            'content_type': content_type
        })

    keys = cache.keys()
    stats = cache.get_stats()
    return jsonify({
        'total': len(keys),
        'stats': stats
    })

@app.route('/api/cache/stream', methods=['GET'])
def api_cache_stream():
    cache_key = request.args.get('cacheKey')
    if not cache_key:
        return jsonify({'success': False, 'error': '缺少cacheKey参数'}), 400

    cache_info = cache.get(cache_key)
    url = None
    if cache_info and isinstance(cache_info, dict):
        url = cache_info.get('url')
    if url:
        sessdata = cache.get('bilibili_sessdata')
        headers = None
        if '_video_' in cache_key or '_audio_' in cache_key:
            headers = {
                'Referer': 'https://www.bilibili.com',
                'Origin': 'https://www.bilibili.com',
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
            }
            if sessdata:
                headers['Cookie'] = f'SESSDATA={sessdata}'
        return stream_with_continue_cache(url, cache_key, headers)

    file_path = FileCache.get_file_path(cache_key)
    if not os.path.exists(file_path):
        return jsonify({'success': False, 'error': '缓存文件不存在'}), 404
    return stream_cached_video(cache_key, '')

@app.route('/api/cache/list', methods=['GET'])
def api_cache_list():
    protocol = request.scheme
    host = request.host
    dynamic_api_base = f'{protocol}://{host}'

    cache_dir = config.CACHE_DIR
    files = []
    if os.path.exists(cache_dir):
        for filename in os.listdir(cache_dir):
            if filename.startswith('.'):
                continue
            file_path = os.path.join(cache_dir, filename)
            if not os.path.isfile(file_path):
                continue
            try:
                files.append({
                    'cacheKey': filename,
                    'size': os.path.getsize(file_path),
                    'mtime': os.path.getmtime(file_path)
                })
            except Exception:
                continue

    import re
    grouped_video = {}
    grouped_audio = {}
    grouped_keys = set()

    for entry in files:
        cache_key = entry['cacheKey']
        m_video = re.match(r'^(\d+_\d+)_video_', cache_key)
        if m_video:
            group_id = m_video.group(1)
            grouped_video[group_id] = entry
            grouped_keys.add(cache_key)
            continue
        m_audio = re.match(r'^(\d+_\d+)_audio_', cache_key)
        if m_audio:
            group_id = m_audio.group(1)
            grouped_audio[group_id] = entry
            grouped_keys.add(cache_key)
            continue

    items = []

    def build_stream(cache_key: str, stream_type: str):
        cache_info = cache.get(cache_key)
        url = cache_info.get('url') if cache_info and isinstance(cache_info, dict) else None
        expected_size = None
        downloading = False
        if cache_info and isinstance(cache_info, dict):
            expected_size = cache_info.get('total_size') or cache_info.get('expected_size')
            downloading = bool(cache_info.get('downloading'))
        status = get_cache_status(cache_key, expected_size)
        stream_url = f"{dynamic_api_base}/api/cache/stream?cacheKey={cache_key}"
        if url:
            from urllib.parse import quote
            stream_url = f"{dynamic_api_base}/api/bilibili/stream-proxy?type={stream_type}&cacheKey={cache_key}&url={quote(url, safe='')}"
        return {
            'cacheKey': cache_key,
            'url': url,
            'streamUrl': stream_url,
            'status': status.get('status'),
            'progress': status.get('progress'),
            'cachedSize': status.get('cached_size'),
            'totalSize': expected_size,
            'downloading': downloading
        }

    group_ids = set(grouped_video.keys()) | set(grouped_audio.keys())
    for group_id in group_ids:
        video_entry = grouped_video.get(group_id)
        audio_entry = grouped_audio.get(group_id)
        video_key = video_entry['cacheKey'] if video_entry else None
        audio_key = audio_entry['cacheKey'] if audio_entry else None

        title = None
        thumbnail = None
        for k in [video_key, audio_key]:
            if not k:
                continue
            info = cache.get(k)
            if info and isinstance(info, dict):
                title = title or info.get('title')
                thumbnail = thumbnail or info.get('thumbnail') or info.get('pic')

        items.append({
            'id': group_id,
            'title': title,
            'thumbnail': thumbnail,
            'video': build_stream(video_key, 'video') if video_key else None,
            'audio': build_stream(audio_key, 'audio') if audio_key else None,
            'updatedAt': max(video_entry['mtime'] if video_entry else 0, audio_entry['mtime'] if audio_entry else 0)
        })

    for entry in files:
        cache_key = entry['cacheKey']
        if cache_key in grouped_keys:
            continue
        cache_info = cache.get(cache_key)
        expected_size = None
        downloading = False
        url = None
        title = None
        thumbnail = None
        if cache_info and isinstance(cache_info, dict):
            expected_size = cache_info.get('total_size') or cache_info.get('expected_size')
            downloading = bool(cache_info.get('downloading'))
            url = cache_info.get('url')
            title = cache_info.get('title')
            thumbnail = cache_info.get('thumbnail') or cache_info.get('pic')
        status = get_cache_status(cache_key, expected_size)
        stream_url = f"{dynamic_api_base}/api/cache/stream?cacheKey={cache_key}"
        if url:
            from urllib.parse import quote
            stream_url = f"{dynamic_api_base}/api/bilibili/stream-proxy?type=video&cacheKey={cache_key}&url={quote(url, safe='')}"
        items.append({
            'id': cache_key,
            'title': title,
            'thumbnail': thumbnail,
            'video': {
                'cacheKey': cache_key,
                'url': url,
                'streamUrl': stream_url,
                'status': status.get('status'),
                'progress': status.get('progress'),
                'cachedSize': status.get('cached_size'),
                'totalSize': expected_size,
                'downloading': downloading
            },
            'audio': None,
            'updatedAt': entry['mtime']
        })

    items.sort(key=lambda x: x.get('updatedAt') or 0, reverse=True)
    return jsonify({'success': True, 'items': items})

@app.route('/api/cache/continue', methods=['POST'])
def api_cache_continue():
    data = request.get_json() or {}
    keys = data.get('cacheKeys')
    if isinstance(keys, str):
        keys = [keys]
    if not keys:
        single = data.get('cacheKey')
        if single:
            keys = [single]

    if not keys:
        return jsonify({'success': False, 'error': '缺少cacheKey参数'}), 400

    url_overrides = data.get('urls') if isinstance(data.get('urls'), dict) else {}

    sessdata = cache.get('bilibili_sessdata')
    bilibili_headers = {
        'Referer': 'https://www.bilibili.com',
        'Origin': 'https://www.bilibili.com',
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    if sessdata:
        bilibili_headers['Cookie'] = f'SESSDATA={sessdata}'

    import threading

    started = []
    for cache_key in keys:
        cache_info = cache.get(cache_key)
        url = url_overrides.get(cache_key)
        if not url and cache_info and isinstance(cache_info, dict):
            url = cache_info.get('url')
        if not url:
            continue

        headers = bilibili_headers if ('_video_' in cache_key or '_audio_' in cache_key) else None

        def run_download(key: str, target_url: str, req_headers):
            try:
                download_to_completion(target_url, key, req_headers)
            except Exception as e:
                print(f'继续下载失败: cacheKey={key}, error={str(e)}')

        thread = threading.Thread(target=run_download, args=(cache_key, url, headers))
        thread.daemon = True
        thread.start()
        started.append(cache_key)

    return jsonify({'success': True, 'started': started})

@app.route('/api/cache/stats', methods=['GET'])
def cache_stats():
    keys = cache.keys()
    stats = cache.get_stats()
    return jsonify({
        'count': len(keys),
        'hits': stats.get('hits', 0),
        'keys': len(keys)
    })

@app.route('/cache/status', methods=['GET'])
def cache_status_check():
    url = request.args.get('url')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        cache_key = f'video_{safe_base64(url)}'
        cached = cache.has(cache_key)
        
        return jsonify({
            'cached': cached,
            'size': '未知'
        })
    except Exception as e:
        print(f'检查缓存状态失败: {str(e)}')
        return jsonify({'error': f'检查缓存状态失败: {str(e)}'}), 500

@app.route('/cache/clear', methods=['POST'])
def clear_cache_endpoint():
    cache.clear()
    FileCache.clear()
    return jsonify({'success': True, 'message': '缓存已清空'})

@app.route('/cache/stats', methods=['GET'])
def cache_stats_endpoint():
    keys = cache.keys()
    stats = cache.get_stats()
    return jsonify({
        'count': len(keys),
        'hits': stats.get('hits', 0),
        'keys': len(keys)
    })

@app.route('/api/cache/<key>', methods=['DELETE'])
def delete_cache(key):
    cache_key = f'video_{key}'
    deleted = cache.delete(cache_key)
    FileCache.delete(cache_key)
    return jsonify({'success': deleted})

@app.route('/api/bilibili/proxy', methods=['GET'])
def api_bilibili_proxy():
    url = request.args.get('url')
    quality = request.args.get('quality', '127')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        cookie = cache.get('bilibili_cookie')
        video_url_data = get_bilibili_video_url(url, cookie, quality, prefer_hevc=False)
        if not video_url_data:
            return jsonify({'error': '无法获取Bilibili视频URL'}), 400
        
        if video_url_data.get('type') == 'dash':
            return jsonify({
                'error': 'DASH格式视频需要使用 /api/bilibili/info 端点获取视频和音频URL',
                'type': 'dash',
                'videoUrl': video_url_data.get('videoUrl'),
                'audioUrl': video_url_data.get('audioUrl')
            }), 400
        
        cache_key = f'bilibili_{safe_base64(url)}_{quality}'
        
        if cache.has(cache_key):
            print(f'缓存命中: {url}')
            return stream_cached_video(cache_key, video_url_data['videoUrl'])
        
        print(f'开始代理Bilibili视频: {url}')
        headers = {'Referer': 'https://www.bilibili.com', 'Origin': 'https://www.bilibili.com'}
        if cookie:
            headers['Cookie'] = cookie
        return proxy_and_cache_video(video_url_data['videoUrl'], cache_key, headers)
    except Exception as e:
        print(f'Bilibili代理失败: {str(e)}')
        return jsonify({'error': f'Bilibili视频代理失败: {str(e)}'}), 500

@app.route('/api/bilibili/preload', methods=['POST'])
def api_bilibili_preload():
    data = request.get_json()
    url = data.get('url')
    quality = data.get('quality', '127')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        cache_key = f'bilibili_{safe_base64(url)}_{quality}'
        
        if cache.has(cache_key):
            return jsonify({'success': True, 'message': 'Bilibili视频已缓存', 'cached': True})
        
        print(f'开始预加载Bilibili视频: {url}')
        cookie = cache.get('bilibili_cookie')
        video_data = get_bilibili_video_url(url, cookie, quality, prefer_hevc=False)
        
        if not video_data:
            return jsonify({'success': False, 'error': '无法获取Bilibili视频URL'})
        
        if video_data.get('type') == 'dash':
            video_cache_key = f'bilibili_video_{safe_base64(video_data["videoUrl"])}'
            audio_cache_key = f'bilibili_audio_{safe_base64(video_data["audioUrl"])}'
            
            if video_data.get('videoUrl') and not cache.has(video_cache_key):
                print('预加载DASH视频流')
                headers = {'Referer': 'https://www.bilibili.com', 'Origin': 'https://www.bilibili.com'}
                if cookie:
                    headers['Cookie'] = cookie
                preload_video(video_data['videoUrl'], video_cache_key, headers)
            
            if video_data.get('audioUrl') and not cache.has(audio_cache_key):
                print('预加载DASH音频流')
                headers = {'Referer': 'https://www.bilibili.com', 'Origin': 'https://www.bilibili.com'}
                if cookie:
                    headers['Cookie'] = cookie
                preload_video(video_data['audioUrl'], audio_cache_key, headers)
            
            cache.set(cache_key, {
                'type': 'dash',
                'videoCacheKey': video_cache_key,
                'audioCacheKey': audio_cache_key
            })
        else:
            headers = {'Referer': 'https://www.bilibili.com', 'Origin': 'https://www.bilibili.com'}
            if cookie:
                headers['Cookie'] = cookie
            preload_video(video_data['videoUrl'], cache_key, headers)
        
        return jsonify({'success': True, 'message': 'Bilibili视频预加载完成'})
    except Exception as e:
        print(f'Bilibili预加载失败: {str(e)}')
        return jsonify({'success': False, 'error': f'Bilibili预加载失败: {str(e)}'})

@app.route('/api/bilibili/logout', methods=['POST'])
def api_bilibili_logout():
    try:
        cache.delete('bilibili_cookie')
        cache.delete('bilibili_sessdata')
        cache.delete('bilibili_qr_key')
        cache.delete('bilibili_qr_expire')
        return jsonify({'success': True, 'message': 'Bilibili登出成功'})
    except Exception as e:
        print(f'Bilibili登出失败: {str(e)}')
        return jsonify({'success': False, 'error': f'Bilibili登出失败: {str(e)}'})

@app.route('/api/bilibili/stream', methods=['GET'])
def api_bilibili_stream():
    """
    统一的 Bilibili 视频流 API
    
    参数:
    - url: Bilibili 视频链接
    - qn: 画质参数 (可选，默认 127 最高画质)
    
    返回:
    - success: 是否成功
    - type: 流类型 (dash/durl)
    - videoUrl: 视频代理URL
    - audioUrl: 音频代理URL
    - videoCacheStatus: 视频缓存状态 (hit/partial/miss)
    - audioCacheStatus: 音频缓存状态
    - videoCacheProgress: 视频缓存进度 (0-100)
    - audioCacheProgress: 音频缓存进度
    - videoInfo: 视频流信息 (分辨率、码率等)
    - audioInfo: 音频流信息 (码率等)
    """
    url = request.args.get('url')
    qn = request.args.get('qn', '127')  # 默认最高画质
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    print(f'收到Bilibili流API请求: URL={url}, qn={qn}')
    
    try:
        # 获取SESSDATA
        sessdata = cache.get('bilibili_sessdata')
        cookie = f'SESSDATA={sessdata}' if sessdata else None
        
        # 提取视频ID
        video_id = extract_bilibili_video_id(url, cookie, retry_count=3)
        if not video_id or not video_id.get('aid') or not video_id.get('cid'):
            print(f'无法提取Bilibili视频ID: {url}')
            return jsonify({'error': '无法提取Bilibili视频ID'}), 400
        
        # 获取视频流信息
        video_data = get_bilibili_video_url(url, sessdata, qn, retry_count=3, prefer_hevc=False)
        if not video_data:
            print(f'无法获取Bilibili视频信息: {url}')
            return jsonify({'error': '无法获取Bilibili视频信息'}), 400
        
        print(f'获取Bilibili视频信息: type={video_data.get("type")}')
        
        # 获取动态API基址
        protocol = request.scheme
        host = request.host
        dynamic_api_base = f'{protocol}://{host}'
        
        # 选择最佳视频和音频流
        if video_data.get('type') == 'dash':
            # 获取所有流信息用于选择最佳流
            video_info = video_data.get('videoInfo')
            audio_info = video_data.get('audioInfo')
            
            # 生成缓存键 - 基于视频规格
            if video_info:
                v_info = video_info
                video_spec = f"{v_info.get('width', 0)}x{v_info.get('height', 0)}_{v_info.get('codecid', 0)}_{round(v_info.get('bandwidth', 0) / 1000)}kbps"
                video_cache_key = f"{video_id['aid']}_{video_id['cid']}_video_{video_spec}"
            else:
                video_cache_key = f"{video_id['aid']}_{video_id['cid']}_video_{qn}"
            
            if audio_info:
                a_info = audio_info
                audio_spec = f"{a_info.get('codecid', 0)}_{round(a_info.get('bandwidth', 0) / 1000)}kbps"
                audio_cache_key = f"{video_id['aid']}_{video_id['cid']}_audio_{audio_spec}"
            else:
                audio_cache_key = f"{video_id['aid']}_{video_id['cid']}_audio_default"
            
            title = video_id.get('title')
            thumbnail = video_id.get('pic')
            if video_data.get('videoUrl'):
                _merge_cache_info(video_cache_key, {'url': video_data.get('videoUrl'), 'title': title, 'thumbnail': thumbnail, 'sourceUrl': url, 'platform': 'bilibili'})
            if video_data.get('audioUrl'):
                _merge_cache_info(audio_cache_key, {'url': video_data.get('audioUrl'), 'title': title, 'thumbnail': thumbnail, 'sourceUrl': url, 'platform': 'bilibili'})

            # 获取缓存状态
            video_expected_size = video_info.get('size') if video_info else None
            audio_expected_size = audio_info.get('size') if audio_info else None
            
            video_cache_info = get_cache_status(video_cache_key, video_expected_size)
            audio_cache_info = get_cache_status(audio_cache_key, audio_expected_size)
            
            print(f'视频缓存状态: {video_cache_info}')
            print(f'音频缓存状态: {audio_cache_info}')
            
            # 构建代理URL
            from urllib.parse import quote
            proxy_video_url = f"{dynamic_api_base}/api/bilibili/stream-proxy?type=video&cacheKey={video_cache_key}&url={quote(video_data['videoUrl'], safe='')}" if video_data.get('videoUrl') else None
            proxy_audio_url = f"{dynamic_api_base}/api/bilibili/stream-proxy?type=audio&cacheKey={audio_cache_key}&url={quote(video_data['audioUrl'], safe='')}" if video_data.get('audioUrl') else None
            
            return jsonify({
                'success': True,
                'type': 'dash',
                'bvid': video_id.get('bvid', ''),
                'aid': video_id.get('aid', ''),
                'cid': video_id.get('cid', ''),
                'title': title,
                'thumbnail': thumbnail,
                'videoUrl': proxy_video_url,
                'audioUrl': proxy_audio_url,
                'videoCacheStatus': video_cache_info['status'],
                'audioCacheStatus': audio_cache_info['status'],
                'videoCacheProgress': video_cache_info['progress'],
                'audioCacheProgress': audio_cache_info['progress'],
                'videoCachedSize': video_cache_info['cached_size'],
                'audioCachedSize': audio_cache_info['cached_size'],
                'videoInfo': video_info,
                'audioInfo': audio_info
            })
        else:
            # DURL 格式 (无单独音频)
            video_cache_key = f"{video_id['aid']}_{video_id['cid']}_video_{qn}"
            title = video_id.get('title')
            thumbnail = video_id.get('pic')
            if video_data.get('videoUrl'):
                _merge_cache_info(video_cache_key, {'url': video_data.get('videoUrl'), 'title': title, 'thumbnail': thumbnail, 'sourceUrl': url, 'platform': 'bilibili'})
            video_cache_info = get_cache_status(video_cache_key)
            
            from urllib.parse import quote
            proxy_video_url = f"{dynamic_api_base}/api/bilibili/stream-proxy?type=video&cacheKey={video_cache_key}&url={quote(video_data['videoUrl'], safe='')}" if video_data.get('videoUrl') else None
            
            return jsonify({
                'success': True,
                'type': 'durl',
                'bvid': video_id.get('bvid', ''),
                'aid': video_id.get('aid', ''),
                'cid': video_id.get('cid', ''),
                'title': title,
                'thumbnail': thumbnail,
                'videoUrl': proxy_video_url,
                'audioUrl': None,
                'videoCacheStatus': video_cache_info['status'],
                'audioCacheStatus': None,
                'videoCacheProgress': video_cache_info['progress'],
                'audioCacheProgress': None,
                'videoCachedSize': video_cache_info['cached_size'],
                'audioCachedSize': None,
                'videoInfo': video_data.get('videoInfo'),
                'audioInfo': None
            })
    except Exception as e:
        print(f'获取Bilibili流信息失败: {str(e)}')
        import traceback
        traceback.print_exc()
        return jsonify({'error': f'获取Bilibili流信息失败: {str(e)}'}), 500

@app.route('/api/bilibili/stream-proxy', methods=['GET'])
def api_bilibili_stream_proxy():
    """
    Bilibili 流代理端点，支持边播放边缓存，命中缓存，继续缓存
    """
    url = request.args.get('url')
    cache_key = request.args.get('cacheKey')
    stream_type = request.args.get('type', 'video')  # video 或 audio
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    effective_cache_key = cache_key or f'bilibili_{stream_type}_{safe_base64(url)}'
    
    # 获取保存的 SESSDATA
    sessdata = cache.get('bilibili_sessdata')
    
    try:
        print(f'Bilibili流代理: type={stream_type}, cacheKey={effective_cache_key}')
        
        headers = {
            'Referer': 'https://www.bilibili.com',
            'Origin': 'https://www.bilibili.com',
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        }
        if sessdata:
            headers['Cookie'] = f'SESSDATA={sessdata}'
        
        # 使用支持断点续传的流式代理
        return stream_with_continue_cache(url, effective_cache_key, headers)
    except Exception as e:
        print(f'Bilibili流代理失败: {str(e)}')
        import traceback
        traceback.print_exc()
        return jsonify({'error': f'Bilibili流代理失败: {str(e)}'}), 500

@app.route('/api/coursera/setCookie', methods=['POST'])
def api_coursera_set_cookie():
    data = request.get_json()
    cauth = data.get('cauth')
    
    if not cauth:
        return jsonify({'error': '缺少CAUTH参数'}), 400
    
    try:
        cache.set('coursera_cauth', cauth)
        # 保存到文件
        from app.auth import save_coursera_cookie
        save_coursera_cookie(cauth)
        return jsonify({'success': True, 'message': 'Coursera CAUTH已设置'})
    except Exception as e:
        print(f'设置Coursera CAUTH失败: {str(e)}')
        return jsonify({'error': f'设置Coursera CAUTH失败: {str(e)}'}), 500

@app.route('/api/coursera/checkCookie', methods=['GET'])
def api_coursera_check_cookie():
    cauth = cache.get('coursera_cauth')
    return jsonify({
        'success': True,
        'hasCookie': bool(cauth)
    })

@app.route('/api/coursera/parse', methods=['GET'])
def api_coursera_parse():
    url = request.args.get('url')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        cauth = cache.get('coursera_cauth')
        if not cauth:
            return jsonify({'error': '未设置Coursera CAUTH，请先登录'}), 401
        
        video_info = get_coursera_video_info(url)
        if not video_info:
            return jsonify({'error': '无法获取Coursera视频信息'}), 400
        
        # 转换数据格式以匹配前端期望
        modules_for_frontend = []
        for module in video_info.get('modules', []):
            # 收集模块中所有课程的视频项目
            videos = []
            for lesson in module.get('lessons', []):
                for item in lesson.get('items', []):
                    videos.append({
                        'title': item.get('name', ''),
                        'type': item.get('type', 'unknown'),
                        'url': item.get('id'),  # 用于后续获取视频
                        'isLocked': item.get('isLocked', False),
                    })
            
            modules_for_frontend.append({
                'name': module.get('name', ''),
                'videos': videos
            })
        
        return jsonify({
            'success': True,
            'course_name': video_info.get('courseName', ''),
            'course_id': video_info.get('courseId', ''),
            'modules': modules_for_frontend
        })
    except Exception as e:
        print(f'解析Coursera视频失败: {str(e)}')
        import traceback
        traceback.print_exc()
        return jsonify({'error': f'解析Coursera视频失败: {str(e)}'}), 500

def format_duration(seconds):
    """格式化时长"""
    if not seconds:
        return '未知'
    minutes = int(seconds) // 60
    secs = int(seconds) % 60
    if minutes > 0:
        return f'{minutes}分{secs}秒'
    return f'{secs}秒'

@app.route('/api/coursera/video', methods=['GET'])
def api_coursera_video():
    """获取 Coursera 视频的真实播放 URL"""
    course_id = request.args.get('courseId')
    item_id = request.args.get('itemId')
    
    if not course_id or not item_id:
        return jsonify({'error': '缺少courseId或itemId参数'}), 400
    
    try:
        cauth = cache.get('coursera_cauth')
        if not cauth:
            return jsonify({'error': '未设置Coursera CAUTH，请先登录'}), 401
        
        video_data = get_coursera_video_url(course_id, item_id)
        if not video_data:
            return jsonify({'error': '无法获取Coursera视频URL'}), 400
        
        return jsonify({
            'success': True,
            'data': video_data
        })
    except Exception as e:
        print(f'获取Coursera视频失败: {str(e)}')
        import traceback
        traceback.print_exc()
        return jsonify({'error': f'获取视频失败: {str(e)}'}), 500

@app.route('/api/coursera/proxy', methods=['GET'])
def api_coursera_proxy():
    url = request.args.get('url')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        cauth = cache.get('coursera_cauth')
        if not cauth:
            return jsonify({'error': '未设置Coursera CAUTH，请先登录'}), 401
        
        cache_key = f'coursera_{safe_base64(url)}'
        
        if cache.has(cache_key):
            print(f'使用缓存: {url}')
            return stream_cached_video(cache_key, url)
        
        print(f'开始代理: {url}')
        headers = {'Cookie': f'CAUTH={cauth}'}
        return proxy_and_cache_video(url, cache_key, headers)
    except Exception as e:
        print(f'代理失败: {str(e)}')
        return jsonify({'error': f'Coursera代理失败: {str(e)}'}), 500

@app.route('/api/coursera/clearCookie', methods=['POST'])
def api_coursera_clear_cookie():
    try:
        cache.delete('coursera_cauth')
        return jsonify({'success': True, 'message': 'Coursera CAUTH已清除'})
    except Exception as e:
        print(f'清除Coursera CAUTH失败: {str(e)}')
        return jsonify({'success': False, 'error': f'清除Coursera CAUTH失败: {str(e)}'})

@app.route('/api/cache', methods=['DELETE'])
def clear_cache():
    cache.clear()
    FileCache.clear()
    return jsonify({'success': True, 'message': '缓存已清空'})

@app.route('/api/bilibili/cache', methods=['POST'])
def bilibili_cache():
    data = request.get_json()
    url = data.get('url')
    bvid = data.get('bvid')
    
    if not url:
        return jsonify({'success': False, 'error': '缺少URL参数'}), 400
    
    print(f'收到Bilibili缓存请求: URL={url}, BV={bvid}')
    
    try:
        sessdata = cache.get('bilibili_sessdata')
        
        # 先获取视频ID和基本信息
        video_id_info = extract_bilibili_video_id(url, sessdata, retry_count=3)
        if not video_id_info:
            return jsonify({'success': False, 'error': '无法获取视频ID'}), 400
        
        # 获取视频详细信息（标题、缩略图等）
        video_basic_info = video_id_info
        
        # 获取视频流URL
        video_data = get_bilibili_video_url(url, sessdata, qn=None, retry_count=3, prefer_hevc=False)
        
        if not video_data:
            return jsonify({'success': False, 'error': '无法获取视频信息'}), 400
        
        print(f'视频信息: type={video_data.get("type")}, videoUrl={video_data.get("videoUrl") is not None}, audioUrl={video_data.get("audioUrl") is not None}')
        
        import threading
        
        def cache_video_task():
            try:
                bilibili_headers = {
                    'Referer': 'https://www.bilibili.com',
                    'Origin': 'https://www.bilibili.com',
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
                }
                if sessdata:
                    bilibili_headers['Cookie'] = f'SESSDATA={sessdata}'
                
                # 保存视频元数据到缓存
                video_cache_key = video_data.get('videoCacheKey')
                audio_cache_key = video_data.get('audioCacheKey')
                
                # 为视频缓存保存元数据
                if video_cache_key:
                    existing_video_cache = cache.get(video_cache_key)
                    video_meta = {
                        'url': video_data.get('videoUrl'),
                        'title': video_basic_info.get('title'),
                        'pic': video_basic_info.get('pic'),
                        'thumbnail': video_basic_info.get('pic'),
                        'duration': video_basic_info.get('duration'),
                        'bvid': video_basic_info.get('bvid'),
                        'aid': video_basic_info.get('aid'),
                        'cid': video_basic_info.get('cid')
                    }
                    if existing_video_cache and isinstance(existing_video_cache, dict):
                        video_meta.update(existing_video_cache)
                    cache.set(video_cache_key, video_meta)
                    print(f'已保存视频元数据: {video_cache_key}')
                
                # 为音频缓存保存元数据
                if audio_cache_key:
                    existing_audio_cache = cache.get(audio_cache_key)
                    audio_meta = {
                        'url': video_data.get('audioUrl'),
                        'title': video_basic_info.get('title'),
                        'pic': video_basic_info.get('pic'),
                        'thumbnail': video_basic_info.get('pic'),
                        'duration': video_basic_info.get('duration'),
                        'bvid': video_basic_info.get('bvid'),
                        'aid': video_basic_info.get('aid'),
                        'cid': video_basic_info.get('cid')
                    }
                    if existing_audio_cache and isinstance(existing_audio_cache, dict):
                        audio_meta.update(existing_audio_cache)
                    cache.set(audio_cache_key, audio_meta)
                    print(f'已保存音频元数据: {audio_cache_key}')
                
                # 开始下载视频
                if video_data.get('videoUrl'):
                    video_url = video_data['videoUrl']
                    print(f'开始缓存视频: {video_url}')
                    download_to_completion(video_url, video_cache_key, bilibili_headers)
                    print(f'视频缓存完成: {video_cache_key}')
                
                # 开始下载音频
                if video_data.get('audioUrl'):
                    audio_url = video_data['audioUrl']
                    print(f'开始缓存音频: {audio_url}')
                    download_to_completion(audio_url, audio_cache_key, bilibili_headers)
                    print(f'音频缓存完成: {audio_cache_key}')
                
                print(f'视频缓存完成: {url}')
            except Exception as e:
                print(f'缓存任务失败: {str(e)}')
        
        thread = threading.Thread(target=cache_video_task)
        thread.daemon = True
        thread.start()
        
        return jsonify({
            'success': True,
            'message': '缓存任务已启动',
            'videoCacheKey': video_data.get('videoCacheKey'),
            'audioCacheKey': video_data.get('audioCacheKey')
        })
    except Exception as e:
        print(f'缓存请求失败: {str(e)}')
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/health', methods=['GET'])
def health_check():
    return jsonify({'status': 'ok', 'message': '服务器运行正常'})

if __name__ == '__main__':
    print(f'服务器启动在端口 {config.PORT}')
    print(f'缓存目录: {config.CACHE_DIR}')
    app.run(host='0.0.0.0', port=config.PORT, debug=True)
