import requests
from typing import Optional, Dict, Any, List
import config
from app.cache_manager import cache

def get_coursera_video_info(course_slug: str) -> Optional[Dict[str, Any]]:
    cauth = cache.get('coursera_cauth')
    if not cauth:
        return None
    
    headers = {
        'Cookie': f'CAUTH={cauth}',
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    
    try:
        url = f'{config.COURSERA_API_BASE}/onDemandCourseMaterials.v2/?q=slug&slug={course_slug}&includes=modules,lessons,items,tracks&showLockedItems=true&fields=onDemandCourseMaterialItems.v2(contentSummary)'
        response = requests.get(url, headers=headers, timeout=15)
        response.raise_for_status()
        
        data = response.json()
        if not data.get('elements'):
            return None
        
        course_data = data['elements'][0]
        course_id = course_data['id']
        course_name = course_data['name']
        
        linked = data.get('linked', {})
        modules = []
        videos = []
        
        for module_id in course_data.get('moduleIds', []):
            module_data = linked.get('onDemandCourseMaterialModules.v1', {}).get(module_id, {})
            module = {
                'id': module_id,
                'name': module_data.get('name', ''),
                'lessons': []
            }
            
            for lesson_id in module_data.get('lessonIds', []):
                lesson_data = linked.get('onDemandCourseMaterialLessons.v1', {}).get(lesson_id, {})
                lesson = {
                    'id': lesson_id,
                    'name': lesson_data.get('name', ''),
                    'items': []
                }
                
                for item_id in lesson_data.get('itemIds', []):
                    item_data = linked.get('onDemandCourseMaterialItems.v2', {}).get(item_id, {})
                    content_summary = item_data.get('contentSummary', {})
                    
                    if content_summary.get('contentType') == 'lecture':
                        video = {
                            'id': item_id,
                            'title': item_data.get('name', ''),
                            'duration': content_summary.get('duration', 0),
                            'lectureId': content_summary.get('id', ''),
                            'assetId': content_summary.get('assetId', ''),
                            'slug': content_summary.get('slug', '')
                        }
                        videos.append(video)
                        lesson['items'].append(video)
                
                if lesson['items']:
                    module['lessons'].append(lesson)
            
            if module['lessons']:
                modules.append(module)
        
        return {
            'courseId': course_id,
            'courseName': course_name,
            'modules': modules,
            'videos': videos
        }
    except requests.RequestException as e:
        print(f'获取Coursera课程信息失败: {str(e)}')
        return None

def get_coursera_video_url(lecture_id: str, asset_id: str) -> Optional[str]:
    cauth = cache.get('coursera_cauth')
    if not cauth:
        return None
    
    headers = {
        'Cookie': f'CAUTH={cauth}',
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    
    try:
        url = f'{config.COURSERA_API_BASE}/assets.v1/{asset_id}?fields=videos'
        response = requests.get(url, headers=headers, timeout=15)
        response.raise_for_status()
        
        data = response.json()
        if not data.get('elements'):
            return None
        
        asset_data = data['elements'][0]
        videos = asset_data.get('videos', {})
        
        if videos:
            video_url = None
            for quality in ['1080', '720', '540', '360', '270']:
                if quality in videos:
                    video_url = videos[quality].get('mp4Url')
                    if video_url:
                        break
            
            return video_url
    except requests.RequestException as e:
        print(f'获取Coursera视频URL失败: {str(e)}')
    
    return None
