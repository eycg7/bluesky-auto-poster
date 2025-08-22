#!/usr/bin/env python3
"""
Bluesky Web Interface
Web-based drag-and-drop interface for posting images to Bluesky
"""

import os
import sys
import json
import hashlib
import mimetypes
import io
import base64
from datetime import datetime
from pathlib import Path
import sqlite3
import threading
import time
from typing import List, Dict, Any
import uuid

from flask import Flask, render_template, request, jsonify, send_from_directory, session
from flask_cors import CORS
from werkzeug.utils import secure_filename
from PIL import Image
from atproto import Client, models
from cryptography.fernet import Fernet

# Import your existing SecureConfig class
import sys
from pathlib import Path
# Add parent directory to path
sys.path.append(str(Path(__file__).parent.parent))
from bluesky_poster import SecureConfig

app = Flask(__name__)
app.secret_key = os.urandom(24)  # For session management
CORS(app)

# Configuration
UPLOAD_FOLDER = 'temp_uploads'
THUMBNAIL_FOLDER = 'thumbnails'
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB
ALLOWED_EXTENSIONS = {'jpg', 'jpeg', 'png', 'gif', 'webp'}

# Create necessary folders
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(THUMBNAIL_FOLDER, exist_ok=True)
os.makedirs('static', exist_ok=True)

# Global storage for uploaded files (in production, use Redis or database)
uploaded_files = {}

class BlueskyWebPoster:
    """Handle Bluesky posting from web interface"""
    
    def __init__(self):
        self.client = None
        self.authenticated = False
        self.config = self._load_config()
    
    def _load_config(self):
        """Load configuration from existing config.json"""
        try:
            config_manager = SecureConfig()
            return config_manager.load_config()
        except:
            return None
    
    def authenticate(self):
        """Authenticate with Bluesky"""
        if not self.config:
            return False
        
        try:
            self.client = Client()
            self.client.login(
                self.config['username'],
                self.config['password']
            )
            self.authenticated = True
            return True
        except Exception as e:
            print(f"Authentication failed: {e}")
            self.authenticated = False
            return False
    
    def compress_image(self, img_data, max_size_kb=950):
        """Compress image to meet Bluesky's size requirements"""
        if len(img_data) <= max_size_kb * 1024:
            return img_data
        
        max_size_bytes = max_size_kb * 1024
        img = Image.open(io.BytesIO(img_data))
        
        # Convert RGBA to RGB if necessary
        if img.mode in ('RGBA', 'LA', 'P'):
            rgb_img = Image.new('RGB', img.size, (255, 255, 255))
            rgb_img.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
            img = rgb_img
        
        quality = 95
        while quality > 60:
            buffer = io.BytesIO()
            img.save(buffer, format='JPEG', quality=quality, optimize=True)
            if buffer.tell() <= max_size_bytes:
                buffer.seek(0)
                return buffer.read()
            quality -= 5
        
        # Final attempt with resize
        width, height = img.size
        img = img.resize((int(width * 0.8), int(height * 0.8)), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        img.save(buffer, format='JPEG', quality=70, optimize=True)
        buffer.seek(0)
        return buffer.read()
    
    def post_image(self, image_data, caption, tags, alt_text=None):
        """Post a single image to Bluesky"""
        if not self.authenticated:
            if not self.authenticate():
                return False, "Authentication failed"
        
        try:
            # Compress if needed
            compressed_data = self.compress_image(image_data)
            
            # Upload image
            upload = self.client.upload_blob(compressed_data)
            
            # Build caption with tags
            full_caption = caption
            if tags:
                hashtags = ' '.join([f'#{tag.strip()}' if not tag.startswith('#') else tag.strip() for tag in tags])
                full_caption = f"{caption}\n\n{hashtags}"
            
            # Create image embed
            images = [models.AppBskyEmbedImages.Image(
                alt=alt_text or caption[:100],
                image=upload.blob
            )]
            
            embed = models.AppBskyEmbedImages.Main(images=images)
            
            # Create post
            post = self.client.send_post(
                text=full_caption,
                embed=embed
            )
            
            return True, post.uri
        
        except Exception as e:
            return False, str(e)

# Initialize poster
poster = BlueskyWebPoster()

def allowed_file(filename):
    """Check if file extension is allowed"""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def create_thumbnail(image_path, size=(200, 200)):
    """Create thumbnail for an image"""
    img = Image.open(image_path)
    img.thumbnail(size)
    
    # Save thumbnail
    thumb_filename = f"thumb_{Path(image_path).stem}.jpg"
    thumb_path = os.path.join(THUMBNAIL_FOLDER, thumb_filename)
    
    # Convert to RGB if necessary
    if img.mode in ('RGBA', 'LA', 'P'):
        rgb_img = Image.new('RGB', img.size, (255, 255, 255))
        rgb_img.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
        img = rgb_img
    
    img.save(thumb_path, 'JPEG', quality=85)
    return thumb_filename

@app.route('/')
def index():
    """Main dashboard page"""
    return render_template('dashboard.html')

@app.route('/upload', methods=['POST'])
def upload_files():
    """Handle file uploads"""
    if 'files[]' not in request.files:
        return jsonify({'error': 'No files provided'}), 400
    
    files = request.files.getlist('files[]')
    uploaded = []
    
    for file in files:
        if file and allowed_file(file.filename):
            # Generate unique ID for this upload
            file_id = str(uuid.uuid4())
            filename = secure_filename(file.filename)
            
            # Save original file
            file_path = os.path.join(UPLOAD_FOLDER, f"{file_id}_{filename}")
            file.save(file_path)
            
            # Create thumbnail
            thumb_filename = create_thumbnail(file_path)
            
            # Store file info
            file_info = {
                'id': file_id,
                'filename': filename,
                'path': file_path,
                'thumbnail': thumb_filename,
                'size': os.path.getsize(file_path),
                'uploaded_at': datetime.now().isoformat(),
                'tags': [],
                'caption': 'This is an AI generated image. Does not relate to any real person or persons.',
                'alt_text': f'AI-generated image: {filename}'
            }
            
            uploaded_files[file_id] = file_info
            uploaded.append(file_info)
    
    return jsonify({'success': True, 'files': uploaded})

@app.route('/thumbnail/<filename>')
def serve_thumbnail(filename):
    """Serve thumbnail images"""
    return send_from_directory(THUMBNAIL_FOLDER, filename)

@app.route('/update_tags', methods=['POST'])
def update_tags():
    """Update tags for selected files"""
    data = request.json
    file_ids = data.get('file_ids', [])
    tags = data.get('tags', [])
    caption = data.get('caption', '')
    
    for file_id in file_ids:
        if file_id in uploaded_files:
            uploaded_files[file_id]['tags'] = tags
            if caption:
                uploaded_files[file_id]['caption'] = caption
    
    return jsonify({'success': True})

@app.route('/post_to_bluesky', methods=['POST'])
def post_to_bluesky():
    """Post selected images to Bluesky"""
    data = request.json
    file_ids = data.get('file_ids', [])
    
    if not file_ids:
        return jsonify({'error': 'No files selected'}), 400
    
    results = []
    
    for file_id in file_ids:
        if file_id not in uploaded_files:
            continue
        
        file_info = uploaded_files[file_id]
        
        # Read image data
        with open(file_info['path'], 'rb') as f:
            image_data = f.read()
        
        # Post to Bluesky
        success, result = poster.post_image(
            image_data,
            file_info['caption'],
            file_info['tags'],
            file_info.get('alt_text')
        )
        
        results.append({
            'file_id': file_id,
            'filename': file_info['filename'],
            'success': success,
            'result': result
        })
        
        # Add delay between posts
        if len(file_ids) > 1:
            time.sleep(5)  # 5 seconds between posts
        
        # Clean up if successful
        if success:
            try:
                os.remove(file_info['path'])
                thumb_path = os.path.join(THUMBNAIL_FOLDER, file_info['thumbnail'])
                if os.path.exists(thumb_path):
                    os.remove(thumb_path)
                del uploaded_files[file_id]
            except:
                pass
    
    return jsonify({'success': True, 'results': results})

@app.route('/clear_all', methods=['POST'])
def clear_all():
    """Clear all uploaded files"""
    for file_id, file_info in uploaded_files.items():
        try:
            os.remove(file_info['path'])
            thumb_path = os.path.join(THUMBNAIL_FOLDER, file_info['thumbnail'])
            if os.path.exists(thumb_path):
                os.remove(thumb_path)
        except:
            pass
    
    uploaded_files.clear()
    return jsonify({'success': True})

@app.route('/get_files', methods=['GET'])
def get_files():
    """Get list of uploaded files"""
    return jsonify({'files': list(uploaded_files.values())})

if __name__ == '__main__':
    print("\n" + "="*50)
    print("BLUESKY WEB INTERFACE")
    print("="*50)
    print("\nStarting web server...")
    print("Open your browser and go to: http://localhost:5000")
    print("Press Ctrl+C to stop\n")
    
    # Test authentication on startup
    if poster.authenticate():
        print("✓ Bluesky authentication successful")
    else:
        print("⚠ Bluesky authentication failed - check config.json")
    
    app.run(debug=True, port=8080)