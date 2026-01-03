import os
from dotenv import load_dotenv

load_dotenv()

PORT = int(os.getenv('PORT', 3000))
PRELOAD_SIZE = int(os.getenv('PRELOAD_SIZE', 5 * 1024 * 1024))
CACHE_TTL = int(os.getenv('CACHE_TTL', 3600))
CACHE_DIR = os.path.join(os.path.dirname(__file__), 'cache')
SESSDATA_FILE = os.path.join(os.path.dirname(__file__), 'sessdata.json')
COURSERA_COOKIE_FILE = os.path.join(os.path.dirname(__file__), 'coursera_cookie.json')
YOUTUBE_COOKIE_FILE = os.path.join(os.path.dirname(__file__), 'youtube_cookie.json')

COURSERA_API_BASE = 'https://api.coursera.org/api'

if not os.path.exists(CACHE_DIR):
    os.makedirs(CACHE_DIR, exist_ok=True)
