import re
import requests
from typing import Optional, Dict, Any
import config
from app.cache_manager import cache

def extract_bilibili_video_id(url: str, cookie: Optional[str] = None, retry_count: int = 3) -> Optional[Dict[str, str]]:
    print(f'开始提取Bilibili视频ID: URL={url}, hasCookie={bool(cookie)}')
    
    for attempt in range(retry_count):
        try:
            bvid = None
            aid = None
            
            bvid_match = re.search(r'BV([0-9a-zA-Z]+)', url)
            if bvid_match:
                bvid = bvid_match.group(0)
            
            avid_match = re.search(r'av(\d+)', url, re.IGNORECASE)
            if avid_match:
                aid = avid_match.group(1)
            
            if not bvid and not aid:
                print(f'无法从URL提取BV号或AV号: {url}')
                return None
            
            param = f'bvid={bvid}' if bvid else f'aid={aid}'
            api_url = f'https://api.bilibili.com/x/web-interface/view?{param}'
            
            print(f'尝试 {attempt + 1}/{retry_count}: 请求API: {api_url}')
            
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                'Referer': 'https://www.bilibili.com',
                'Accept': 'application/json, text/plain, */*',
                'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
                'Accept-Encoding': 'gzip, deflate, br'
            }
            
            if cookie:
                headers['Cookie'] = cookie
            
            response = requests.get(api_url, headers=headers, timeout=10)
            print(f'API响应状态码: {response.status_code}')
            
            response.raise_for_status()
            data = response.json()
            
            print(f'API响应数据: code={data.get("code")}, message={data.get("message")}')
            
            if data.get('code') == 0:
                video_data = data.get('data', {})
                aid = video_data.get('aid')
                cid = video_data.get('cid')
                
                if aid and cid:
                    print(f'成功提取视频ID: aid={aid}, cid={cid}, bvid={video_data.get("bvid")}')
                    return {
                        'aid': str(aid),
                        'cid': str(cid),
                        'bvid': video_data.get('bvid'),
                        'title': video_data.get('title'),
                        'duration': str(video_data.get('duration')) if video_data.get('duration') is not None else None,
                        'pic': video_data.get('pic'),
                    }
                else:
                    print(f'API返回数据缺少aid或cid: aid={aid}, cid={cid}')
            else:
                print(f'API返回错误: code={data.get("code")}, message={data.get("message")}')
                
        except requests.exceptions.Timeout as e:
            print(f'请求超时 (尝试 {attempt + 1}/{retry_count}): {str(e)}')
            if attempt < retry_count - 1:
                continue
        except requests.exceptions.HTTPError as e:
            print(f'HTTP错误 (尝试 {attempt + 1}/{retry_count}): {str(e)}')
            if attempt < retry_count - 1:
                continue
        except requests.RequestException as e:
            print(f'网络请求失败 (尝试 {attempt + 1}/{retry_count}): {str(e)}')
            if attempt < retry_count - 1:
                continue
        except Exception as e:
            print(f'未知错误 (尝试 {attempt + 1}/{retry_count}): {str(e)}')
            if attempt < retry_count - 1:
                continue
    
    print(f'提取Bilibili视频ID失败，已重试 {retry_count} 次')
    return None

def get_bilibili_video_url(url: str, cookie: Optional[str] = None, qn: Optional[str] = None, retry_count: int = 3, prefer_hevc: bool = False) -> Optional[Dict[str, Any]]:
    print(f'开始获取Bilibili视频URL: URL={url}, qn={qn or "default"}, hasCookie={bool(cookie)}')
    
    for attempt in range(retry_count):
        try:
            cached_sessdata = cache.get('bilibili_sessdata')
            effective_cookie = cookie or cached_sessdata
            cookie_header = None
            if effective_cookie:
                effective_cookie_str = str(effective_cookie)
                cookie_header = effective_cookie_str if effective_cookie_str.startswith('SESSDATA=') else f'SESSDATA={effective_cookie_str}'
            
            print(f'尝试 {attempt + 1}/{retry_count}: 使用Cookie={bool(cookie_header)}')
            
            video_id = extract_bilibili_video_id(url, cookie_header)
            if not video_id or not video_id.get('aid') or not video_id.get('cid'):
                print(f'无法提取Bilibili视频ID (尝试 {attempt + 1}/{retry_count})')
                if attempt < retry_count - 1:
                    continue
                return None
            
            print(f'获取Bilibili视频: aid={video_id["aid"]}, cid={video_id["cid"]}, qn={qn or "default"}, hasCookie={bool(cookie_header)}')
            
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                'Referer': 'https://www.bilibili.com',
                'Origin': 'https://www.bilibili.com',
                'Accept': 'application/json, text/plain, */*'
            }
            
            if cookie_header:
                headers['Cookie'] = cookie_header

            def pick_url(stream: Dict[str, Any]) -> Optional[str]:
                direct = stream.get('baseUrl') or stream.get('base_url') or stream.get('url')
                if direct:
                    return direct
                backups = (
                    stream.get('backupUrl')
                    or stream.get('backup_url')
                    or stream.get('backup_urls')
                    or stream.get('backup')
                )
                if isinstance(backups, list) and backups:
                    return backups[0]
                return None

            def build_playurl_variants(primary_qn: str) -> list:
                fallbacks = ['127', '120', '116', '112', '80', '64', '32', '16']
                qualities = [primary_qn] + [q for q in fallbacks if q != primary_qn]
                variants = [
                    {'qn': primary_qn, 'fnval': '4048', 'fourk': '1'},
                    {'qn': primary_qn, 'fnval': '16', 'fourk': '1'},
                    {'qn': primary_qn, 'fnval': '0', 'fourk': '0'},
                ]
                for q in qualities[1:4]:
                    variants.append({'qn': q, 'fnval': '16', 'fourk': '1'})
                return variants

            quality = qn or '127'
            for variant in build_playurl_variants(quality):
                params = {
                    'qn': variant['qn'],
                    'otype': 'json',
                    'fourk': variant['fourk'],
                    'fnver': '0',
                    'fnval': variant['fnval'],
                    'cid': video_id['cid']
                }
                if video_id.get('bvid'):
                    params['bvid'] = video_id['bvid']
                else:
                    params['avid'] = video_id['aid']

                print(f'请求播放URL API: qn={params["qn"]}, fnval={params["fnval"]}, fourk={params["fourk"]}')

                response = requests.get('https://api.bilibili.com/x/player/playurl', params=params, headers=headers, timeout=15)
                print(f'播放URL API响应状态码: {response.status_code}')

                response.raise_for_status()
                data = response.json()

                print(f'播放URL API响应数据: code={data.get("code")}, message={data.get("message")}')

                if data.get('code') != 0 or not data.get('data'):
                    continue

                play_data = data.get('data', {})

                if play_data.get('dash') and play_data['dash'].get('video'):
                    dash_data = play_data['dash']
                    video_streams = dash_data.get('video', [])
                    audio_streams = dash_data.get('audio', [])

                    print(f'检测到DASH格式: video_streams={len(video_streams)}, audio_streams={len(audio_streams)}')

                    if video_streams:
                        best = get_best_bilibili_streams(video_streams, audio_streams, allow_av1=False, prefer_hevc=prefer_hevc)
                        video_info = best.get('video')
                        video_url = pick_url(video_info) if video_info else None
                        if not video_url:
                            for v in video_streams:
                                video_url = pick_url(v)
                                if video_url:
                                    video_info = v
                                    break

                        if video_url:
                            print(f'获取到DASH视频URL: {video_url[:100]}...')

                            audio_url = None
                            audio_info = best.get('audio')
                            if audio_info:
                                audio_url = pick_url(audio_info)
                            if not audio_url and audio_streams:
                                for a in audio_streams:
                                    audio_url = pick_url(a)
                                    if audio_url:
                                        audio_info = a
                                        break

                            if audio_url:
                                print(f'获取到DASH音频URL: {audio_url[:100]}...')

                            print('成功获取DASH视频信息')
                            return {
                                'type': 'dash',
                                'videoUrl': video_url,
                                'audioUrl': audio_url,
                                'videoInfo': video_info,
                                'audioInfo': audio_info
                            }

                if play_data.get('durl') and len(play_data['durl']) > 0:
                    entry = play_data['durl'][0]
                    video_url = entry.get('url')
                    if not video_url:
                        backups = entry.get('backup_url') or entry.get('backupUrl')
                        if isinstance(backups, list) and backups:
                            video_url = backups[0]

                    if video_url:
                        print(f'获取到DURL视频URL: {video_url[:100]}...')
                        print('成功获取DURL视频信息')
                        return {
                            'type': 'durl',
                            'videoUrl': video_url,
                            'audioUrl': None,
                            'videoInfo': None,
                            'audioInfo': None
                        }

            print(f'未找到Bilibili视频URL (尝试 {attempt + 1}/{retry_count})')
            if attempt < retry_count - 1:
                continue
            return None
            
        except requests.exceptions.Timeout as e:
            print(f'请求超时 (尝试 {attempt + 1}/{retry_count}): {str(e)}')
            if attempt < retry_count - 1:
                continue
        except requests.exceptions.HTTPError as e:
            print(f'HTTP错误 (尝试 {attempt + 1}/{retry_count}): {str(e)}')
            if attempt < retry_count - 1:
                continue
        except requests.RequestException as e:
            print(f'网络请求失败 (尝试 {attempt + 1}/{retry_count}): {str(e)}')
            if attempt < retry_count - 1:
                continue
        except Exception as e:
            print(f'未知错误 (尝试 {attempt + 1}/{retry_count}): {str(e)}')
            if attempt < retry_count - 1:
                continue
    
    print(f'获取Bilibili视频URL失败，已重试 {retry_count} 次')
    return None

def get_best_bilibili_streams(video_streams: list, audio_streams: list, allow_av1: bool = False, prefer_hevc: bool = False) -> dict:
    best_video = None
    best_audio = None

    def area(item: dict) -> int:
        w = item.get('width') or 0
        h = item.get('height') or 0
        try:
            return int(w) * int(h)
        except Exception:
            return 0

    def parse_fps(item: dict) -> float:
        v = item.get('frame_rate') or item.get('fps') or 0
        if isinstance(v, (int, float)):
            return float(v)
        if isinstance(v, str):
            if '/' in v:
                parts = v.split('/', 1)
                try:
                    return float(parts[0]) / float(parts[1])
                except Exception:
                    return 0.0
            try:
                return float(v)
            except Exception:
                return 0.0
        return 0.0

    def codec_rank(item: dict) -> int:
        codecid = item.get('codecid')
        if prefer_hevc:
            if codecid == 12:
                return 30
            if codecid == 7:
                return 20
        else:
            if codecid == 7:
                return 30
            if codecid == 12:
                return 20
        if codecid == 13:
            return 10 if allow_av1 else -100
        return 0

    if video_streams:
        candidates = list(video_streams)
        if not allow_av1:
            non_av1 = [v for v in candidates if v.get('codecid') != 13]
            if non_av1:
                candidates = non_av1

        max_area = 0
        for v in candidates:
            max_area = max(max_area, area(v))

        top = [v for v in candidates if area(v) == max_area] if max_area else candidates

        best_video = sorted(
            top,
            key=lambda x: (codec_rank(x), parse_fps(x), x.get('bandwidth', 0)),
            reverse=True
        )[0]
        print(
            f'选择最佳视频流: {best_video.get("width")}x{best_video.get("height")}, '
            f'codecid={best_video.get("codecid")}, codec={best_video.get("codecs")}, '
            f'bandwidth={best_video.get("bandwidth")}'
        )

    if audio_streams:
        best_audio = sorted(audio_streams, key=lambda x: x.get('bandwidth', 0), reverse=True)[0]
        print(
            f'选择最佳音频流: codecid={best_audio.get("codecid")}, codec={best_audio.get("codecs")}, '
            f'bandwidth={best_audio.get("bandwidth")}'
        )

    return {'video': best_video, 'audio': best_audio}
