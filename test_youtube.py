#!/usr/bin/env python
"""
YouTube 视频加载测试脚本
测试 yt-dlp 是否能正确获取视频信息
"""

import sys
import os

# 添加项目路径
sys.path.insert(0, os.path.dirname(__file__))

from app.youtube import get_youtube_video_info, get_youtube_video_url, extract_video_id

def test_extract_video_id():
    """测试视频 ID 提取"""
    print("=== 测试视频 ID 提取 ===")
    
    test_urls = [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtu.be/dQw4w9WgXcQ",
        "https://www.youtube.com/embed/dQw4w9WgXcQ",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        "dQw4w9WgXcQ",
    ]
    
    for url in test_urls:
        video_id = extract_video_id(url)
        print(f"  URL: {url}")
        print(f"  Video ID: {video_id}")
        assert video_id == "dQw4w9WgXcQ", f"Expected dQw4w9WgXcQ, got {video_id}"
    
    print("✅ 视频 ID 提取测试通过\n")

def test_get_video_info(video_id: str = "dQw4w9WgXcQ"):
    """测试获取视频信息"""
    print(f"=== 测试获取视频信息 (Video ID: {video_id}) ===")
    
    url = f"https://www.youtube.com/watch?v={video_id}"
    info = get_youtube_video_info(url)
    
    if info:
        print(f"✅ 成功获取视频信息")
        print(f"  标题: {info.get('title')}")
        print(f"  时长: {info.get('duration')} 秒")
        print(f"  上传者: {info.get('uploader')}")
        print(f"  视频格式数量: {len(info.get('video_formats', []))}")
        print(f"  音频格式数量: {len(info.get('audio_formats', []))}")
        
        # 显示前 3 个视频格式
        video_formats = info.get('video_formats', [])[:3]
        print(f"\n  前 3 个视频格式:")
        for fmt in video_formats:
            print(f"    - {fmt.get('format_id')}: {fmt.get('width')}x{fmt.get('height')} {fmt.get('ext')} ({fmt.get('format_note')})")
        
        return True
    else:
        print("❌ 获取视频信息失败")
        return False

def test_get_video_url(video_id: str = "dQw4w9WgXcQ"):
    """测试获取视频播放 URL"""
    print(f"\n=== 测试获取视频播放 URL (Video ID: {video_id}) ===")
    
    url = f"https://www.youtube.com/watch?v={video_id}"
    result = get_youtube_video_url(url, "best")
    
    if result:
        print(f"✅ 成功获取视频 URL")
        print(f"  类型: {result.get('type')}")
        print(f"  视频 URL: {result.get('videoUrl', '')[:100]}..." if result.get('videoUrl') else "  视频 URL: None")
        print(f"  音频 URL: {result.get('audioUrl', '')[:100]}..." if result.get('audioUrl') else "  音频 URL: None")
        
        video_info = result.get('videoInfo', {})
        print(f"  分辨率: {video_info.get('width')}x{video_info.get('height')}")
        print(f"  格式: {video_info.get('ext')}")
        
        return True
    else:
        print("❌ 获取视频 URL 失败")
        return False

def main():
    print("YouTube 视频加载测试")
    print("=" * 50)
    
    # 测试视频 ID 提取
    test_extract_video_id()
    
    # 使用公开视频测试
    test_video_id = "dQw4w9WgXcQ"  # Rick Astley - Never Gonna Give You Up
    
    # 测试获取视频信息
    info_success = test_get_video_info(test_video_id)
    
    # 测试获取视频 URL
    url_success = test_get_video_url(test_video_id)
    
    print("\n" + "=" * 50)
    print("测试结果:")
    print(f"  视频信息获取: {'✅ 通过' if info_success else '❌ 失败'}")
    print(f"  视频 URL 获取: {'✅ 通过' if url_success else '❌ 失败'}")
    
    if info_success and url_success:
        print("\n🎉 所有测试通过！YouTube 视频加载功能正常。")
        return 0
    else:
        print("\n⚠️ 部分测试失败，请检查错误信息。")
        return 1

if __name__ == "__main__":
    sys.exit(main())
