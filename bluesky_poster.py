#!/usr/bin/env python3
"""
Bluesky Auto Poster
Automatically posts images from a watched folder to Bluesky
"""

import os
import sys
import time
import json
import hashlib
import logging
from datetime import datetime
from pathlib import Path
import sqlite3
from typing import Optional
import mimetypes
import threading
import io

# Third-party imports
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler
from atproto import Client, models
from PIL import Image
import requests
from cryptography.fernet import Fernet
import base64

class SecureConfig:
    """Handle secure storage and retrieval of credentials"""
    
    def __init__(self, config_file='config.json'):
        self.config_file = config_file
        self.key_file = '.encryption_key'
        self.key = self._load_or_generate_key()
        self.cipher = Fernet(self.key)
        
    def _load_or_generate_key(self):
        """Load existing key or generate new one"""
        if os.path.exists(self.key_file):
            with open(self.key_file, 'rb') as f:
                return f.read()
        else:
            key = Fernet.generate_key()
            with open(self.key_file, 'wb') as f:
                f.write(key)
            # Set restrictive permissions on key file
            os.chmod(self.key_file, 0o600)
            return key
    
    def save_config(self, username, password, watch_folder=None):
        """Save encrypted configuration"""
        config = {
            'username': self._encrypt(username),
            'password': self._encrypt(password),
            'watch_folder': watch_folder or 'bsky_genai_pics',
            'post_delay': 5,  # Seconds between posts to avoid rate limiting
            'max_retries': 3
        }
        
        with open(self.config_file, 'w') as f:
            json.dump(config, f, indent=2)
        
        # Set restrictive permissions
        os.chmod(self.config_file, 0o600)
        print(f"✓ Configuration saved to {self.config_file}")
    
    def load_config(self):
        """Load and decrypt configuration"""
        if not os.path.exists(self.config_file):
            raise FileNotFoundError(
                f"Configuration file {self.config_file} not found. "
                "Please run setup first."
            )
        
        with open(self.config_file, 'r') as f:
            config = json.load(f)
        
        # Decrypt sensitive fields
        config['username'] = self._decrypt(config['username'])
        config['password'] = self._decrypt(config['password'])
        
        return config
    
    def _encrypt(self, text):
        """Encrypt text"""
        return base64.b64encode(
            self.cipher.encrypt(text.encode())
        ).decode()
    
    def _decrypt(self, encrypted_text):
        """Decrypt text"""
        return self.cipher.decrypt(
            base64.b64decode(encrypted_text.encode())
        ).decode()


class ImageHandler(FileSystemEventHandler):
    """Handle new images added to the watched folder"""
    
    def __init__(self, poster):
        self.poster = poster
        self.valid_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}
        self.processed_files = set()  # Track processed files
        
    def on_created(self, event):
        """Handle file creation events"""
        if not event.is_directory:
            self._process_image(event.src_path)
    
    def on_modified(self, event):
        """Handle file modification events (for Mac/Windows compatibility)"""
        if not event.is_directory:
            self._process_image(event.src_path)
    
    def on_moved(self, event):
        """Handle file move events (drag and drop)"""
        if not event.is_directory:
            self._process_image(event.dest_path)
    
    def _process_image(self, file_path_str):
        """Process an image file"""
        file_path = Path(file_path_str)
        
        # Check if it's an image file
        if file_path.suffix.lower() not in self.valid_extensions:
            return
        
        # Skip if already processed in this session
        if file_path_str in self.processed_files:
            return
        
        # Skip files in processed or failed folders
        if 'processed' in str(file_path) or 'failed' in str(file_path):
            return
        
        # Wait for file to be fully written
        time.sleep(2)
        
        # Check file is accessible and complete
        if not self._is_file_ready(file_path):
            return
        
        # Mark as processed for this session
        self.processed_files.add(file_path_str)
        
        logging.info(f"New image detected: {file_path.name}")
        
        # Post to Bluesky
        success = self.poster.post_image(str(file_path))
        
        if success:
            # Move to processed folder
            self._move_to_processed(file_path)
        else:
            # Move to failed folder for manual review
            self._move_to_failed(file_path)
    
    def _is_file_ready(self, file_path):
        """Check if file is fully written and accessible"""
        try:
            # Try to open the file exclusively
            with open(file_path, 'rb') as f:
                # Try to read the file
                f.read(1)
            
            # Verify it's a valid image
            img = Image.open(file_path)
            img.verify()
            return True
        except:
            return False
    
    def _move_to_processed(self, file_path):
        """Move successfully posted images to processed folder"""
        processed_dir = file_path.parent / 'processed'
        processed_dir.mkdir(exist_ok=True)
        
        new_path = processed_dir / file_path.name
        if new_path.exists():
            # Add timestamp if file exists
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            new_path = processed_dir / f"{file_path.stem}_{timestamp}{file_path.suffix}"
        
        file_path.rename(new_path)
        logging.info(f"Moved to processed: {new_path.name}")
    
    def _move_to_failed(self, file_path):
        """Move failed images to failed folder for review"""
        failed_dir = file_path.parent / 'failed'
        failed_dir.mkdir(exist_ok=True)
        
        new_path = failed_dir / file_path.name
        if new_path.exists():
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            new_path = failed_dir / f"{file_path.stem}_{timestamp}{file_path.suffix}"
        
        file_path.rename(new_path)
        logging.warning(f"Moved to failed: {new_path.name}")


class BlueskyAutoPoster:
    """Main class for posting images to Bluesky"""
    
    def __init__(self, config):
        self.config = config
        self.client = None
        self.db_conn = None
        self.db_lock = threading.Lock()  # Thread lock for database operations
        self.authenticated = False
        
        # Setup components
        self._setup_logging()
        self._setup_database()
        self._create_folders()
        
    def _setup_logging(self):
        """Configure logging for audit trail"""
        log_dir = Path('logs')
        log_dir.mkdir(exist_ok=True)
        
        log_file = log_dir / f'bluesky_poster_{datetime.now().strftime("%Y%m%d")}.log'
        
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(levelname)s - %(message)s',
            handlers=[
                logging.FileHandler(log_file),
                logging.StreamHandler(sys.stdout)
            ]
        )
        
        logging.info("="*50)
        logging.info("Bluesky Auto Poster Started")
        logging.info("="*50)
    
    def _setup_database(self):
        """Initialize SQLite database for tracking"""
        db_dir = Path('data')
        db_dir.mkdir(exist_ok=True)
        
        # Allow connection to be used across threads
        self.db_path = db_dir / 'posted_images.db'
        self.db_conn = sqlite3.connect(self.db_path, check_same_thread=False)
        cursor = self.db_conn.cursor()
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS posted_images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_hash TEXT UNIQUE NOT NULL,
                file_name TEXT NOT NULL,
                file_path TEXT,
                post_uri TEXT,
                posted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                status TEXT NOT NULL,
                error_message TEXT
            )
        ''')
        
        self.db_conn.commit()
        logging.info("✓ Database initialized")
    
    def _create_folders(self):
        """Create necessary folder structure"""
        watch_folder = Path(self.config['watch_folder'])
        watch_folder.mkdir(exist_ok=True)
        
        # Create subfolders
        (watch_folder / 'processed').mkdir(exist_ok=True)
        (watch_folder / 'failed').mkdir(exist_ok=True)
        
        logging.info(f"✓ Watch folder ready: {watch_folder}")
    
    def authenticate(self):
        """Authenticate with Bluesky"""
        try:
            self.client = Client()
            self.client.login(
                self.config['username'],
                self.config['password']
            )
            self.authenticated = True
            logging.info("✓ Successfully authenticated with Bluesky")
            return True
        except Exception as e:
            logging.error(f"✗ Authentication failed: {str(e)}")
            self.authenticated = False
            return False
    
    def _get_file_hash(self, file_path):
        """Calculate SHA256 hash of file"""
        sha256_hash = hashlib.sha256()
        with open(file_path, "rb") as f:
            for byte_block in iter(lambda: f.read(4096), b""):
                sha256_hash.update(byte_block)
        return sha256_hash.hexdigest()
    
    def _is_already_posted(self, file_hash):
        """Check if image was already posted"""
        with self.db_lock:
            cursor = self.db_conn.cursor()
            cursor.execute(
                "SELECT id FROM posted_images WHERE file_hash = ? AND status = 'success'",
                (file_hash,)
            )
            return cursor.fetchone() is not None
    
    def _validate_image(self, file_path):
        """Validate image file for security and compatibility"""
        try:
            # Check file size (max 10MB for initial processing)
            max_size = 10 * 1024 * 1024
            file_size = os.path.getsize(file_path)
            if file_size > max_size:
                logging.error(f"File too large for processing: {file_size/1024/1024:.1f}MB (max 10MB)")
                return False
            
            # Verify it's a valid image
            img = Image.open(file_path)
            img.verify()
            
            # Reopen for dimensions check
            img = Image.open(file_path)
            width, height = img.size
            
            # Check dimensions (reasonable limits)
            if width > 4000 or height > 4000:
                logging.error(f"Image dimensions too large: {width}x{height}")
                return False
            
            # Warn if compression will be needed
            if file_size > 950 * 1024:
                logging.info(f"⚠ Image will be compressed: {file_size/1024/1024:.1f}MB > 950KB limit")
            
            logging.info(f"✓ Image validated: {width}x{height}, {file_size} bytes")
            return True
            
        except Exception as e:
            logging.error(f"Image validation failed: {str(e)}")
            return False
    
    def _generate_caption(self, file_path):
        """Generate caption for the image post"""
        # Fixed warning message for all posts with hashtags
        caption = "#AIGenerated #DigitalArt"
        
        # You can customize hashtags here if you want
        # Add more hashtags: #leonardoai #aiartwork #aiphoto
        
        return caption
    
    def _compress_image(self, file_path, max_size_kb=950):
        """Compress image to meet Bluesky's size requirements"""
        max_size_bytes = max_size_kb * 1024
        
        img = Image.open(file_path)
        
        # Convert RGBA to RGB if necessary (for JPEG compatibility)
        if img.mode in ('RGBA', 'LA', 'P'):
            rgb_img = Image.new('RGB', img.size, (255, 255, 255))
            rgb_img.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
            img = rgb_img
        
        # Start with original dimensions
        width, height = img.size
        quality = 95
        
        # Try progressively lower quality and smaller dimensions
        while True:
            # Save to bytes buffer
            buffer = io.BytesIO()
            img.save(buffer, format='JPEG', quality=quality, optimize=True)
            size = buffer.tell()
            
            if size <= max_size_bytes:
                logging.info(f"✓ Image compressed: {size/1024:.1f}KB (quality={quality}, size={img.size})")
                buffer.seek(0)
                return buffer.read()
            
            # Try reducing quality first
            if quality > 70:
                quality -= 5
            # Then try reducing dimensions
            elif width > 1200 or height > 1200:
                # Scale down by 10%
                width = int(width * 0.9)
                height = int(height * 0.9)
                img = Image.open(file_path)
                if img.mode in ('RGBA', 'LA', 'P'):
                    rgb_img = Image.new('RGB', img.size, (255, 255, 255))
                    rgb_img.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
                    img = rgb_img
                img = img.resize((width, height), Image.Resampling.LANCZOS)
                quality = 90  # Reset quality after resize
            else:
                # Final attempt with minimum settings
                width = min(width, 1000)
                height = min(height, 1000)
                img = img.resize((width, height), Image.Resampling.LANCZOS)
                buffer = io.BytesIO()
                img.save(buffer, format='JPEG', quality=60, optimize=True)
                buffer.seek(0)
                logging.warning(f"⚠ Maximum compression applied: {buffer.tell()/1024:.1f}KB")
                return buffer.read()
    
    def post_image(self, file_path):
        """Post image to Bluesky"""
        if not self.authenticated:
            if not self.authenticate():
                return False
        
        # Calculate file hash
        file_hash = self._get_file_hash(file_path)
        file_name = Path(file_path).name
        
        # Check if already posted (optional - can be disabled)
        check_duplicates = self.config.get('check_duplicates', False)
        if check_duplicates and self._is_already_posted(file_hash):
            logging.info(f"⊘ Image already posted: {file_name}")
            return True  # Consider it success to move to processed
        
        # Validate image
        if not self._validate_image(file_path):
            self._log_to_database(file_hash, file_name, file_path, None, 'failed', 'Validation failed')
            return False
        
        # Post to Bluesky
        retries = 0
        max_retries = self.config.get('max_retries', 3)
        
        while retries < max_retries:
            try:
                # Read image data
                with open(file_path, 'rb') as f:
                    img_data = f.read()
                
                # Check if image needs compression (Bluesky limit is ~976KB)
                if len(img_data) > 950 * 1024:  # 950KB to be safe
                    logging.info(f"Image too large ({len(img_data)/1024/1024:.1f}MB), compressing...")
                    img_data = self._compress_image(file_path)
                
                # Get MIME type
                mime_type, _ = mimetypes.guess_type(file_path)
                if not mime_type:
                    mime_type = 'image/jpeg'
                
                # Upload image
                upload = self.client.upload_blob(img_data)
                
                # Generate caption
                caption = self._generate_caption(file_path)
                
                # Create custom ALT text
                alt_text = "This is an AI generated image and does not relate to any real person or persons. #AIArt #AIGenerated #DigitalArt"
                
                
                # Create image embed with proper format
                images = [models.AppBskyEmbedImages.Image(
                    alt= alt_text,  # Alt text max 1000 chars
                    image=upload.blob
                )]
                
                embed = models.AppBskyEmbedImages.Main(images=images)
                
                # Create post
                post = self.client.send_post(
                    text=caption,
                    embed=embed
                )
                
                # Log success
                self._log_to_database(file_hash, file_name, file_path, post.uri, 'success', None)
                logging.info(f"✓ Successfully posted: {file_name}")
                logging.info(f"  Post URI: {post.uri}")
                
                # Rate limiting delay
                time.sleep(self.config.get('post_delay', 5))
                
                return True
                
            except Exception as e:
                retries += 1
                error_msg = str(e)
                logging.error(f"✗ Attempt {retries}/{max_retries} failed: {error_msg}")
                
                if retries < max_retries:
                    time.sleep(5 * retries)  # Exponential backoff
                else:
                    self._log_to_database(file_hash, file_name, file_path, None, 'failed', error_msg)
                    return False
        
        return False
    
    def _log_to_database(self, file_hash, file_name, file_path, post_uri, status, error_message):
        """Log posting attempt to database"""
        with self.db_lock:
            cursor = self.db_conn.cursor()
            cursor.execute('''
                INSERT OR REPLACE INTO posted_images 
                (file_hash, file_name, file_path, post_uri, status, error_message, posted_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (file_hash, file_name, file_path, post_uri, status, error_message, datetime.now()))
            self.db_conn.commit()
    
    def start_watching(self):
        """Start watching the folder for new images"""
        watch_folder = Path(self.config['watch_folder'])
        
        # Create event handler and observer
        event_handler = ImageHandler(self)
        observer = Observer()
        observer.schedule(event_handler, str(watch_folder), recursive=False)
        
        # Start watching
        observer.start()
        logging.info(f"👁 Watching folder: {watch_folder}")
        
        # Process any existing images in the folder on startup
        self._process_existing_images(watch_folder)
        
        logging.info("Press Ctrl+C to stop...")
        
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            observer.stop()
            logging.info("\n✓ Stopping watcher...")
        
        observer.join()
        self.cleanup()
    
    def _process_existing_images(self, watch_folder):
        """Process any images already in the folder when starting"""
        logging.info("Checking for existing images...")
        
        valid_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}
        processed_count = 0
        
        for file_path in watch_folder.iterdir():
            if file_path.is_file() and file_path.suffix.lower() in valid_extensions:
                # Skip files in subdirectories
                if file_path.parent == watch_folder:
                    logging.info(f"Found existing image: {file_path.name}")
                    success = self.post_image(str(file_path))
                    
                    if success:
                        # Move to processed folder
                        processed_dir = watch_folder / 'processed'
                        processed_dir.mkdir(exist_ok=True)
                        new_path = processed_dir / file_path.name
                        if new_path.exists():
                            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
                            new_path = processed_dir / f"{file_path.stem}_{timestamp}{file_path.suffix}"
                        file_path.rename(new_path)
                        processed_count += 1
                        logging.info(f"Processed existing image: {file_path.name}")
                    
                    # Add delay between processing existing images
                    time.sleep(self.config.get('post_delay', 5))
        
        if processed_count > 0:
            logging.info(f"✓ Processed {processed_count} existing images")
    
    def cleanup(self):
        """Clean up resources"""
        if self.db_conn:
            self.db_conn.close()
        logging.info("✓ Cleanup complete")


def main():
    """Main entry point"""
    print("\n" + "="*50)
    print("BLUESKY AUTO POSTER")
    print("="*50 + "\n")
    
    # Load configuration
    config_manager = SecureConfig()
    
    try:
        config = config_manager.load_config()
        print("✓ Configuration loaded\n")
    except FileNotFoundError:
        print("✗ Configuration not found")
        print("Please run: python setup.py")
        sys.exit(1)
    
    # Create and start poster
    poster = BlueskyAutoPoster(config)
    
    # Authenticate
    if not poster.authenticate():
        print("\n✗ Failed to authenticate with Bluesky")
        print("Please check your credentials and run setup.py again")
        sys.exit(1)
    
    # Start watching
    poster.start_watching()


if __name__ == "__main__":
    main()