import os
import json
import hashlib
import time
from threading import Lock
from collections import OrderedDict
from typing import Optional, Any
import config

class MemoryCache:
    def __init__(self, ttl: int = config.CACHE_TTL):
        self.cache = OrderedDict()
        self.ttl = ttl
        self.lock = Lock()
    
    def _is_expired(self, item: dict) -> bool:
        return time.time() > item['expires']
    
    def get(self, key: str) -> Optional[Any]:
        with self.lock:
            if key in self.cache:
                item = self.cache[key]
                if not self._is_expired(item):
                    self.cache.move_to_end(key)
                    return item['value']
                else:
                    del self.cache[key]
        return None
    
    def set(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        with self.lock:
            expires = time.time() + (ttl if ttl is not None else self.ttl)
            self.cache[key] = {'value': value, 'expires': expires}
            self.cache.move_to_end(key)
    
    def has(self, key: str) -> bool:
        with self.lock:
            if key in self.cache:
                if not self._is_expired(self.cache[key]):
                    return True
                else:
                    del self.cache[key]
        return False
    
    def delete(self, key: str) -> bool:
        with self.lock:
            if key in self.cache:
                del self.cache[key]
                return True
        return False
    
    def clear(self) -> None:
        with self.lock:
            self.cache.clear()
    
    def keys(self) -> list:
        with self.lock:
            self._cleanup_expired()
            return list(self.cache.keys())
    
    def get_stats(self) -> dict:
        with self.lock:
            self._cleanup_expired()
            return {
                'keys': len(self.cache),
                'ttl': self.ttl
            }
    
    def _cleanup_expired(self) -> None:
        expired_keys = [k for k, v in self.cache.items() if self._is_expired(v)]
        for key in expired_keys:
            del self.cache[key]

class FileCache:
    @staticmethod
    def get_cache_key(url: str) -> str:
        return hashlib.md5(url.encode()).hexdigest()
    
    @staticmethod
    def get_file_path(cache_key: str) -> str:
        return os.path.join(config.CACHE_DIR, cache_key)
    
    @staticmethod
    def exists(cache_key: str) -> bool:
        return os.path.exists(FileCache.get_file_path(cache_key))
    
    @staticmethod
    def read(cache_key: str, chunk_size: int = 8192):
        file_path = FileCache.get_file_path(cache_key)
        if not os.path.exists(file_path):
            return None
        
        with open(file_path, 'rb') as f:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    break
                yield chunk
    
    @staticmethod
    def write(cache_key: str, data_stream, total_size: Optional[int] = None) -> int:
        file_path = FileCache.get_file_path(cache_key)
        written = 0
        
        with open(file_path, 'wb') as f:
            for chunk in data_stream:
                f.write(chunk)
                written += len(chunk)
                if total_size and written >= total_size:
                    break
        
        return written
    
    @staticmethod
    def delete(cache_key: str) -> bool:
        file_path = FileCache.get_file_path(cache_key)
        if os.path.exists(file_path):
            os.remove(file_path)
            return True
        return False
    
    @staticmethod
    def clear() -> None:
        if os.path.exists(config.CACHE_DIR):
            for filename in os.listdir(config.CACHE_DIR):
                file_path = os.path.join(config.CACHE_DIR, filename)
                if os.path.isfile(file_path):
                    os.remove(file_path)

cache = MemoryCache()
