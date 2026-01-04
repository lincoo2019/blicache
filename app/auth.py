import os
import json
import re
from flask import request, jsonify
import qrcode
from io import BytesIO
import base64
import requests
from app.cache_manager import cache
import config

def load_sessdata():
    try:
        if os.path.exists(config.SESSDATA_FILE):
            with open(config.SESSDATA_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                sessdata = data.get('sessdata')
                if sessdata:
                    cache.set('bilibili_sessdata', sessdata)
                    print('已加载保存的登录状态')
    except Exception as e:
        print(f'加载登录状态失败: {str(e)}')

def save_sessdata(sessdata):
    try:
        with open(config.SESSDATA_FILE, 'w', encoding='utf-8') as f:
            json.dump({'sessdata': sessdata, 'timestamp': int(os.path.getmtime(config.SESSDATA_FILE)) if os.path.exists(config.SESSDATA_FILE) else 0}, f)
        print('登录状态已保存')
    except Exception as e:
        print(f'保存登录状态失败: {str(e)}')

def clear_sessdata():
    try:
        if os.path.exists(config.SESSDATA_FILE):
            os.remove(config.SESSDATA_FILE)
            print('登录状态已清除')
    except Exception as e:
        print(f'清除登录状态失败: {str(e)}')

def load_coursera_cookie():
    try:
        if os.path.exists(config.COURSERA_COOKIE_FILE):
            with open(config.COURSERA_COOKIE_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                cauth = data.get('cauth')
                if cauth:
                    cache.set('coursera_cauth', cauth)
                    print('已加载保存的Coursera CAUTH')
    except Exception as e:
        print(f'加载Coursera CAUTH失败: {str(e)}')

def save_coursera_cookie(cauth):
    try:
        with open(config.COURSERA_COOKIE_FILE, 'w', encoding='utf-8') as f:
            json.dump({'cauth': cauth, 'timestamp': int(os.path.getmtime(config.COURSERA_COOKIE_FILE)) if os.path.exists(config.COURSERA_COOKIE_FILE) else 0}, f)
        print('Coursera CAUTH已保存')
    except Exception as e:
        print(f'保存Coursera CAUTH失败: {str(e)}')

def clear_coursera_cookie():
    try:
        if os.path.exists(config.COURSERA_COOKIE_FILE):
            os.remove(config.COURSERA_COOKIE_FILE)
            print('Coursera CAUTH已清除')
    except Exception as e:
        print(f'清除Coursera CAUTH失败: {str(e)}')

def load_youtube_cookie():
    try:
        if os.path.exists(config.YOUTUBE_COOKIE_FILE):
            with open(config.YOUTUBE_COOKIE_FILE, 'r', encoding='utf-8') as f:
                data = f.read()
                
            cookie = None
            
            try:
                json_data = json.loads(data)
                cookie = json_data.get('cookie')
            except json.JSONDecodeError:
                print('Cookie文件不是JSON格式，尝试解析Netscape格式')
                lines = data.split('\n')
                cookies = []
                
                allowed_cookie_names = [
                    '__Secure-3PSID',
                    '__Secure-1PSID',
                    'SAPISID',
                    '__Secure-1PAPISID',
                    '__Secure-3PAPISID',
                    '__Secure-1PSIDTS',
                    '__Secure-3PSIDTS',
                    '__Secure-1PSIDCC',
                    '__Secure-3PSIDCC',
                    'SSID',
                    'PREF',
                    'LOGIN_INFO'
                ]
                
                for line in lines:
                    line = line.strip()
                    if line.startswith('# ') or line == '#' or not line:
                        continue
                    
                    if line.startswith('#HttpOnly_'):
                        line = line[10:]
                    
                    parts = line.split('\t')
                    if len(parts) >= 7:
                        cookie_name = parts[5]
                        cookie_value = parts[6]
                        
                        if cookie_name and cookie_value and cookie_name in allowed_cookie_names:
                            clean_value = cookie_value.replace('\r', '').replace('\n', '').strip()
                            if clean_value and '\x00' not in clean_value:
                                cookies.append(f'{cookie_name}={clean_value}')
                
                cookie = '; '.join(cookies)
            
            if cookie:
                cache.set('youtube_cookie', cookie)
                cache.set('youtube_cookie_raw', data)
                print('已加载保存的YouTube Cookie')
                print(f'Cookie长度: {len(cookie)}')
    except Exception as e:
        print(f'加载YouTube Cookie失败: {str(e)}')

def save_youtube_cookie(cookie):
    try:
        with open(config.YOUTUBE_COOKIE_FILE, 'w', encoding='utf-8') as f:
            json.dump({'cookie': cookie, 'timestamp': int(os.path.getmtime(config.YOUTUBE_COOKIE_FILE)) if os.path.exists(config.YOUTUBE_COOKIE_FILE) else 0}, f)
        print('YouTube Cookie已保存')
    except Exception as e:
        print(f'保存YouTube Cookie失败: {str(e)}')

def clear_youtube_cookie():
    try:
        if os.path.exists(config.YOUTUBE_COOKIE_FILE):
            os.remove(config.YOUTUBE_COOKIE_FILE)
            print('YouTube Cookie已清除')
    except Exception as e:
        print(f'清除YouTube Cookie失败: {str(e)}')

def init_auth():
    load_sessdata()
    load_coursera_cookie()
    load_youtube_cookie()

def register_bilibili_routes(app):
    @app.route('/api/getQRInfo', methods=['GET'])
    def get_qr_info():
        try:
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                'Referer': 'https://www.bilibili.com',
                'Accept': 'application/json, text/plain, */*',
                'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
                'Origin': 'https://www.bilibili.com'
            }
            
            response = requests.get('https://passport.bilibili.com/x/passport-login/web/qrcode/generate', headers=headers)
            
            if response.status_code != 200:
                print(f'获取二维码失败: HTTP {response.status_code}')
                print(f'响应内容: {response.text[:500]}')
                return jsonify({'success': False, 'message': f'获取二维码失败: HTTP {response.status_code}'}), 500
            
            try:
                data = response.json()
            except Exception as e:
                print(f'解析JSON失败: {str(e)}')
                print(f'响应内容: {response.text[:500]}')
                return jsonify({'success': False, 'message': f'解析响应失败: {str(e)}'}), 500
            
            if data.get('code') != 0:
                return jsonify({'success': False, 'message': data.get('message')}), 400
            
            qr_data = data.get('data', {})
            qr = qrcode.QRCode(version=1, box_size=10, border=5)
            qr.add_data(qr_data['url'])
            qr.make(fit=True)
            
            img = qr.make_image(fill_color="black", back_color="white")
            buffer = BytesIO()
            img.save(buffer, format='PNG')
            img_str = base64.b64encode(buffer.getvalue()).decode()
            
            return jsonify({
                'success': True,
                'message': '获取成功',
                'data': {
                    'key': qr_data['qrcode_key'],
                    'image': f'data:image/png;base64,{img_str}'
                }
            })
        except Exception as e:
            print(f'获取二维码失败: {str(e)}')
            return jsonify({'success': False, 'message': f'获取二维码失败: {str(e)}'}), 500
    
    @app.route('/api/getQRStatus', methods=['GET'])
    def get_qr_status():
        key = request.args.get('key')
        
        if not key:
            return jsonify({'success': False, 'message': 'key 不能为空'}), 400
        
        try:
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                'Referer': 'https://www.bilibili.com',
                'Accept': 'application/json, text/plain, */*',
                'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
                'Origin': 'https://www.bilibili.com'
            }
            
            response = requests.get('https://passport.bilibili.com/x/passport-login/web/qrcode/poll', 
                                  params={'qrcode_key': key}, 
                                  headers=headers)
            
            if response.status_code != 200:
                print(f'获取二维码状态失败: HTTP {response.status_code}')
                print(f'响应内容: {response.text[:500]}')
                return jsonify({'success': False, 'message': f'获取二维码状态失败: HTTP {response.status_code}'}), 500
            
            try:
                data = response.json()
            except Exception as e:
                print(f'解析JSON失败: {str(e)}')
                print(f'响应内容: {response.text[:500]}')
                return jsonify({'success': False, 'message': f'解析响应失败: {str(e)}'}), 500
            
            if data.get('code') != 0:
                return jsonify({'success': False, 'message': data.get('message')}), 400
            
            status_data = data.get('data', {})
            
            if status_data.get('code') == 0:
                cookies = response.headers.get('set-cookie', '')
                sessdata = None
                
                match = re.search(r'SESSDATA=([^;]+)', cookies)
                if match:
                    sessdata = match.group(1)
                
                if sessdata:
                    cache.set('bilibili_sessdata', sessdata)
                    save_sessdata(sessdata)
                    return jsonify({'success': True, 'message': '登录成功'})
            
            status_messages = {
                86101: '未扫码',
                86090: '二维码已扫码未确认',
                86038: '二维码已过期'
            }
            
            return jsonify({
                'success': False,
                'code': status_data.get('code'),
                'message': status_messages.get(status_data.get('code'), status_data.get('message'))
            })
        except Exception as e:
            print(f'获取二维码状态失败: {str(e)}')
            return jsonify({'success': False, 'message': f'获取二维码状态失败: {str(e)}'}), 500
    
    @app.route('/api/checkLogin', methods=['GET'])
    def check_login():
        sessdata = cache.get('bilibili_sessdata')
        
        if sessdata:
            return jsonify({'success': True, 'message': '已登录'})
        else:
            return jsonify({'success': False, 'message': '未登录'})
    
    @app.route('/api/logout', methods=['POST'])
    def logout():
        cache.delete('bilibili_sessdata')
        clear_sessdata()
        return jsonify({'success': True, 'message': '退出成功'})

def register_coursera_routes(app):
    @app.route('/coursera/setCookie', methods=['POST'])
    def set_coursera_cookie():
        data = request.get_json()
        cauth = data.get('cauth')
        
        if not cauth:
            return jsonify({'error': '缺少CAUTH参数'}), 400
        
        try:
            cache.set('coursera_cauth', cauth)
            save_coursera_cookie(cauth)
            return jsonify({'success': True, 'message': 'Coursera CAUTH已设置'})
        except Exception as e:
            print(f'设置Coursera CAUTH失败: {str(e)}')
            return jsonify({'error': f'设置Coursera CAUTH失败: {str(e)}'}), 500
    
    @app.route('/coursera/checkCookie', methods=['GET'])
    def check_coursera_cookie():
        cauth = cache.get('coursera_cauth')
        return jsonify({
            'success': True,
            'hasCookie': bool(cauth),
            'timestamp': int(os.path.getmtime(config.COURSERA_COOKIE_FILE)) if cauth and os.path.exists(config.COURSERA_COOKIE_FILE) else None
        })
    
    @app.route('/coursera/logout', methods=['POST'])
    def coursera_logout():
        cache.delete('coursera_cauth')
        clear_coursera_cookie()
        return jsonify({'success': True, 'message': 'Coursera CAUTH已清除'})

def register_youtube_routes(app):
    @app.route('/api/youtube/setCookie', methods=['POST'])
    def set_youtube_cookie():
        data = request.get_json()
        cookie = data.get('cookie')
        
        if not cookie:
            return jsonify({'error': '缺少Cookie参数'}), 400
        
        try:
            cache.set('youtube_cookie', cookie)
            save_youtube_cookie(cookie)
            return jsonify({'success': True, 'message': 'YouTube Cookie已设置'})
        except Exception as e:
            print(f'设置YouTube Cookie失败: {str(e)}')
            return jsonify({'error': f'设置YouTube Cookie失败: {str(e)}'}), 500
    
    @app.route('/api/youtube/checkCookie', methods=['GET'])
    def check_youtube_cookie():
        cookie = cache.get('youtube_cookie')
        return jsonify({
            'success': True,
            'hasCookie': bool(cookie),
            'timestamp': int(os.path.getmtime(config.YOUTUBE_COOKIE_FILE)) if cookie and os.path.exists(config.YOUTUBE_COOKIE_FILE) else None
        })
    
    @app.route('/api/youtube/logout', methods=['POST'])
    def youtube_logout():
        cache.delete('youtube_cookie')
        clear_youtube_cookie()
        return jsonify({'success': True, 'message': 'YouTube Cookie已清除'})
