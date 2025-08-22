#!/usr/bin/env python3
"""
Setup script for Bluesky Auto Poster
Configures credentials and settings securely
"""

import os
import sys
import getpass
from pathlib import Path
import json
from cryptography.fernet import Fernet
import base64

class Setup:
    def __init__(self):
        self.config_file = 'config.json'
        self.key_file = '.encryption_key'
        
    def run(self):
        """Run the setup process"""
        print("\n" + "="*50)
        print("BLUESKY AUTO POSTER - SETUP")
        print("="*50 + "\n")
        
        # Check if config exists
        if os.path.exists(self.config_file):
            response = input("Configuration already exists. Overwrite? (y/n): ").lower()
            if response != 'y':
                print("Setup cancelled.")
                return
        
        # Get Bluesky credentials
        print("\n📝 BLUESKY CREDENTIALS")
        print("-" * 30)
        print("Enter your Bluesky account details:")
        print("(Your password will be encrypted and stored securely)\n")
        
        username = input("Bluesky username (e.g., user.bsky.social): ").strip()
        
        # Validate username format
        if not username:
            print("✗ Username cannot be empty")
            sys.exit(1)
        
        if not ('.' in username or '@' in username):
            # Add default domain if not provided
            username = f"{username}.bsky.social"
            print(f"→ Using full handle: {username}")
        
        # Get password securely (hidden input)
        password = getpass.getpass("Bluesky password: ")
        
        if not password:
            print("✗ Password cannot be empty")
            sys.exit(1)
        
        # Confirm password
        password_confirm = getpass.getpass("Confirm password: ")
        
        if password != password_confirm:
            print("✗ Passwords do not match")
            sys.exit(1)
        
        print("\n✓ Credentials received")
        
        # Configure watch folder
        print("\n📁 FOLDER CONFIGURATION")
        print("-" * 30)
        
        default_folder = "bsky_genai_pics"
        folder_input = input(f"Watch folder name (default: {default_folder}): ").strip()
        watch_folder = folder_input if folder_input else default_folder
        
        # Create folder structure
        self._create_folder_structure(watch_folder)
        
        # Advanced settings
        print("\n⚙️  ADVANCED SETTINGS")
        print("-" * 30)
        
        # Post delay
        delay_input = input("Delay between posts in seconds (default: 5): ").strip()
        try:
            post_delay = int(delay_input) if delay_input else 5
        except ValueError:
            post_delay = 5
            print("→ Using default delay: 5 seconds")
        
        # Max retries
        retry_input = input("Maximum retry attempts (default: 3): ").strip()
        try:
            max_retries = int(retry_input) if retry_input else 3
        except ValueError:
            max_retries = 3
            print("→ Using default retries: 3")
        
        # Duplicate checking
        print("\n📸 DUPLICATE CHECKING")
        print("Do you want to prevent posting the same image twice?")
        dup_input = input("Enable duplicate checking? (y/n, default: n): ").strip().lower()
        check_duplicates = dup_input == 'y'
        print(f"→ Duplicate checking: {'Enabled' if check_duplicates else 'Disabled'}")
        
        # Save configuration
        print("\n💾 SAVING CONFIGURATION")
        print("-" * 30)
        
        self._save_config(username, password, watch_folder, post_delay, max_retries, check_duplicates)
        
        # Test authentication
        print("\n🔐 TESTING AUTHENTICATION")
        print("-" * 30)
        
        if self._test_authentication(username, password):
            print("✓ Authentication successful!")
        else:
            print("✗ Authentication failed. Please check your credentials.")
            print("  Make sure you're using your full handle (e.g., user.bsky.social)")
            print("  You can run setup.py again to reconfigure.")
        
        # Print instructions
        self._print_instructions(watch_folder)
    
    def _create_folder_structure(self, watch_folder):
        """Create necessary folders"""
        folders = [
            watch_folder,
            f"{watch_folder}/processed",
            f"{watch_folder}/failed",
            "logs",
            "data"
        ]
        
        for folder in folders:
            Path(folder).mkdir(exist_ok=True)
        
        print(f"✓ Created folder structure")
    
    def _save_config(self, username, password, watch_folder, post_delay, max_retries, check_duplicates):
        """Save encrypted configuration"""
        # Generate or load encryption key
        if os.path.exists(self.key_file):
            with open(self.key_file, 'rb') as f:
                key = f.read()
        else:
            key = Fernet.generate_key()
            with open(self.key_file, 'wb') as f:
                f.write(key)
            os.chmod(self.key_file, 0o600)
        
        # Encrypt credentials
        cipher = Fernet(key)
        encrypted_username = base64.b64encode(
            cipher.encrypt(username.encode())
        ).decode()
        encrypted_password = base64.b64encode(
            cipher.encrypt(password.encode())
        ).decode()
        
        # Save config
        config = {
            'username': encrypted_username,
            'password': encrypted_password,
            'watch_folder': watch_folder,
            'post_delay': post_delay,
            'max_retries': max_retries,
            'check_duplicates': check_duplicates
        }
        
        with open(self.config_file, 'w') as f:
            json.dump(config, f, indent=2)
        
        os.chmod(self.config_file, 0o600)
        print("✓ Configuration saved securely")
    
    def _test_authentication(self, username, password):
        """Test Bluesky authentication"""
        try:
            from atproto import Client
            client = Client()
            client.login(username, password)
            return True
        except ImportError:
            print("⚠ atproto library not installed. Skipping authentication test.")
            print("  Install with: pip install atproto")
            return None
        except Exception as e:
            print(f"  Error: {str(e)}")
            return False
    
    def _print_instructions(self, watch_folder):
        """Print usage instructions"""
        print("\n" + "="*50)
        print("✅ SETUP COMPLETE!")
        print("="*50)
        
        print("\n📋 NEXT STEPS:")
        print("-" * 30)
        print(f"""
1. To start the auto-poster:
   python bluesky_poster.py

2. To post images:
   - Save/copy images to: {watch_folder}/
   - Supported formats: JPG, PNG, GIF, WebP
   - Max file size: 10MB

3. Folder structure:
   {watch_folder}/
   ├── (place new images here)
   ├── processed/  (successful posts)
   └── failed/     (failed posts)

4. Monitoring:
   - Logs: logs/bluesky_poster_YYYYMMDD.log
   - Database: data/posted_images.db

5. To reconfigure:
   python setup.py

6. To run in background (Linux/Mac):
   nohup python bluesky_poster.py > output.log 2>&1 &
   
   Or use the provided systemd service file.

7. Security notes:
   - Credentials are encrypted in config.json
   - Keep .encryption_key file secure
   - Don't share or commit these files
        """)
        
        print("\nPress Enter to exit...")
        input()


if __name__ == "__main__":
    setup = Setup()
    setup.run()