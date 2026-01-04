import requests
from typing import Optional, Dict, Any, List
import config
from app.cache_manager import cache
import re

def extract_course_slug(url_or_slug: str) -> Optional[str]:
    """从 Coursera URL 中提取课程 slug"""
    # 如果已经是 slug（不包含 /），直接返回
    if '/' not in url_or_slug and '.' not in url_or_slug:
        return url_or_slug
    
    # 匹配 Coursera URL 模式
    patterns = [
        r'coursera\.org/learn/([^/?#]+)',  # https://www.coursera.org/learn/machine-learning
        r'coursera\.org/course/([^/?#]+)',  # 旧格式
        r'coursera\.org/specializations/([^/?#]+)',  # 专项课程
    ]
    
    for pattern in patterns:
        match = re.search(pattern, url_or_slug)
        if match:
            return match.group(1)
    
    return None

def get_coursera_video_info(url_or_slug: str) -> Optional[Dict[str, Any]]:
    """获取 Coursera 课程信息，支持 URL 或 slug"""
    course_slug = extract_course_slug(url_or_slug)
    if not course_slug:
        print(f'无法从输入中提取课程 slug: {url_or_slug}')
        return None
    cauth = cache.get('coursera_cauth')
    if not cauth:
        return None
    
    headers = {
        'Cookie': f'CAUTH={cauth}',
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    
    try:
        url = f'{config.COURSERA_API_BASE}/onDemandCourseMaterials.v2/?q=slug&slug={course_slug}&includes=modules,lessons,items,tracks&showLockedItems=true&fields=onDemandCourseMaterialItems.v2(contentSummary)'
        print(f'请求 Coursera API: {url}')
        response = requests.get(url, headers=headers, timeout=15)
        response.raise_for_status()
        
        data = response.json()
        if not data.get('elements'):
            print('Coursera API 返回空 elements')
            return None
        
        course_data = data['elements'][0]
        course_id = course_data.get('id', '')
        course_name = course_data.get('name', '')
        
        # linked 是数组列表，需要转换为便于查找的字典
        linked = data.get('linked', {})
        
        # 将数组转换为以 id 为键的字典
        linked_modules = {m['id']: m for m in linked.get('onDemandCourseMaterialModules.v1', [])}
        linked_lessons = {l['id']: l for l in linked.get('onDemandCourseMaterialLessons.v1', [])}
        linked_items = {i['id']: i for i in linked.get('onDemandCourseMaterialItems.v2', [])}
        
        print(f'课程: {course_name}, 模块数: {len(linked_modules)}, 课程数: {len(linked_lessons)}, 项目数: {len(linked_items)}')
        
        modules = []
        
        # 遍历所有模块
        for module in linked.get('onDemandCourseMaterialModules.v1', []):
            module_obj = {
                'id': module.get('id', ''),
                'name': module.get('name', ''),
                'slug': module.get('slug', ''),
                'lessons': []
            }
            
            # 遍历模块中的课程
            for lesson_id in module.get('lessonIds', []):
                lesson = linked_lessons.get(lesson_id, {})
                lesson_obj = {
                    'id': lesson.get('id', ''),
                    'name': lesson.get('name', ''),
                    'slug': lesson.get('slug', ''),
                    'items': []
                }
                
                # 遍历课程中的项目
                for item_id in lesson.get('itemIds', []):
                    item = linked_items.get(item_id, {})
                    content_summary = item.get('contentSummary', {})
                    item_obj = {
                        'id': item.get('id', ''),
                        'name': item.get('name', ''),
                        'slug': item.get('slug', ''),
                        'type': content_summary.get('typeName', 'unknown'),
                        'isLocked': item.get('isLocked', False),
                    }
                    lesson_obj['items'].append(item_obj)
                
                if lesson_obj['items']:
                    module_obj['lessons'].append(lesson_obj)
            
            if module_obj['lessons']:
                modules.append(module_obj)
        
        return {
            'courseId': course_id,
            'courseName': course_name,
            'courseSlug': course_slug,
            'modules': modules,
        }
    except requests.RequestException as e:
        print(f'获取Coursera课程信息失败: {str(e)}')
        import traceback
        traceback.print_exc()
        return None

def get_coursera_video_url(course_id: str, item_id: str) -> Optional[Dict[str, Any]]:
    """获取 Coursera 视频的真实播放 URL"""
    cauth = cache.get('coursera_cauth')
    if not cauth:
        return None
    
    headers = {
        'Cookie': f'CAUTH={cauth}',
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }
    
    try:
        url = f'{config.COURSERA_API_BASE}/onDemandLectureVideos.v1/{course_id}~{item_id}?includes=video&fields=onDemandVideos.v1(sources,subtitles)'
        print(f'获取Coursera视频: courseId={course_id}, itemId={item_id}')
        print(f'请求URL: {url}')
        
        response = requests.get(url, headers=headers, timeout=15)
        response.raise_for_status()
        
        data = response.json()
        
        if not data.get('elements') or len(data['elements']) == 0:
            print('API未返回视频数据')
            return None
        
        linked = data.get('linked', {})
        videos_data = linked.get('onDemandVideos.v1', [])
        
        if not videos_data:
            print('API未返回视频数据（linked.onDemandVideos.v1）')
            return None
        
        video_data = videos_data[0]
        sources = video_data.get('sources', {})
        by_resolution = sources.get('byResolution', {})
        
        if not by_resolution:
            print('视频数据中不包含byResolution字段')
            return None
        
        # 按分辨率排序
        resolutions = sorted(by_resolution.keys(), key=lambda x: int(x.split('x')[1]) if 'x' in x else 0, reverse=True)
        
        videos = []
        for res in resolutions:
            video_info = by_resolution[res]
            videos.append({
                'resolution': res,
                'url': video_info.get('mp4VideoUrl'),
                'height': int(res.split('x')[1]) if 'x' in res else 0,
                'width': int(res.split('x')[0]) if 'x' in res else 0,
            })
        
        return {
            'videoId': item_id,
            'videos': videos,
            'subtitles': video_data.get('subtitles', [])
        }
    except requests.RequestException as e:
        print(f'获取Coursera视频URL失败: {str(e)}')
        import traceback
        traceback.print_exc()
        return None
