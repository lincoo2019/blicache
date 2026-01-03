from flask import Flask, request, jsonify, Response, send_from_directory
from flask_cors import CORS
import os
import sys
import hashlib

sys.path.insert(0, os.path.dirname(__file__))

from app.cache_manager import cache, FileCache
from app.video_proxy import proxy_and_cache_video, preload_video, stream_cached_video
from app.bilibili import extract_bilibili_video_id, get_bilibili_video_url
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
    
    try:
        video_id = extract_bilibili_video_id(url, cookie)
        if not video_id or not video_id.get('aid') or not video_id.get('cid'):
            return jsonify({'error': '无法提取Bilibili视频ID'}), 400
        
        video_data = get_bilibili_video_url(url, cookie, qn)
        if not video_data:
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
        
        proxy_video_url = f"{dynamic_api_base}/bilibili/video-proxy?cacheKey={video_cache_key}&url={video_data['videoUrl']}" if video_data.get('videoUrl') else None
        proxy_audio_url = f"{dynamic_api_base}/bilibili/audio-proxy?cacheKey={audio_cache_key}&url={video_data['audioUrl']}" if video_data.get('audioUrl') else None
        
        print(f'动态API_BASE: {dynamic_api_base}')
        print(f'视频缓存键: {video_cache_key}')
        print(f'音频缓存键: {audio_cache_key}')
        print(f'代理视频URL: {proxy_video_url[:100] + "..." if proxy_video_url else "null"}')
        print(f'代理音频URL: {proxy_audio_url[:100] + "..." if proxy_audio_url else "null"}')
        
        return jsonify({
            'success': True,
            'type': video_data.get('type'),
            'videoUrl': proxy_video_url,
            'audioUrl': proxy_audio_url,
            'videoInfo': video_data.get('videoInfo'),
            'audioInfo': video_data.get('audioInfo')
        })
    except Exception as e:
        print(f'获取Bilibili视频信息失败: {str(e)}')
        return jsonify({'error': f'获取Bilibili视频信息失败: {str(e)}'}), 500

@app.route('/bilibili/video-proxy', methods=['GET'])
def bilibili_video_proxy():
    url = request.args.get('url')
    cache_key = request.args.get('cacheKey')
    cookie = request.args.get('cookie')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    effective_cache_key = cache_key or f'bilibili_video_{safe_base64(url)}'
    
    try:
        if cache.has(effective_cache_key):
            print(f'视频缓存命中: {effective_cache_key}')
            return stream_cached_video(effective_cache_key, url)
        
        print(f'开始代理Bilibili视频流: {effective_cache_key}')
        headers = {'Referer': 'https://www.bilibili.com', 'Origin': 'https://www.bilibili.com'}
        if cookie:
            headers['Cookie'] = cookie
        return proxy_and_cache_video(url, effective_cache_key, headers)
    except Exception as e:
        print(f'代理Bilibili视频流失败: {str(e)}')
        return jsonify({'error': f'代理Bilibili视频流失败: {str(e)}'}), 500

@app.route('/bilibili/audio-proxy', methods=['GET'])
def bilibili_audio_proxy():
    url = request.args.get('url')
    cache_key = request.args.get('cacheKey')
    cookie = request.args.get('cookie')
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    effective_cache_key = cache_key or f'bilibili_audio_{safe_base64(url)}'
    
    try:
        if cache.has(effective_cache_key):
            print(f'音频缓存命中: {effective_cache_key}')
            return stream_cached_video(effective_cache_key, url)
        
        print(f'开始代理Bilibili音频流: {effective_cache_key}')
        headers = {'Referer': 'https://www.bilibili.com', 'Origin': 'https://www.bilibili.com'}
        if cookie:
            headers['Cookie'] = cookie
        return proxy_and_cache_video(url, effective_cache_key, headers)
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
        video_url_data = get_bilibili_video_url(url, cookie, qn)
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
        video_data = get_bilibili_video_url(url, cookie, qn)
        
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
    
    if not url:
        return jsonify({'error': '缺少URL参数'}), 400
    
    try:
        video_url_data = get_youtube_video_url(url, quality)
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

@app.route('/api/cache/status', methods=['GET'])
def cache_status():
    keys = cache.keys()
    stats = cache.get_stats()
    return jsonify({
        'total': len(keys),
        'stats': stats
    })

@app.route('/api/cache/<key>', methods=['DELETE'])
def delete_cache(key):
    cache_key = f'video_{key}'
    deleted = cache.delete(cache_key)
    FileCache.delete(cache_key)
    return jsonify({'success': deleted})

@app.route('/api/cache', methods=['DELETE'])
def clear_cache():
    cache.clear()
    FileCache.clear()
    return jsonify({'success': True, 'message': '缓存已清空'})

@app.route('/api/health', methods=['GET'])
def health_check():
    return jsonify({'status': 'ok', 'message': '服务器运行正常'})

if __name__ == '__main__':
    print(f'服务器启动在端口 {config.PORT}')
    print(f'缓存目录: {config.CACHE_DIR}')
    app.run(host='0.0.0.0', port=config.PORT, debug=True)
