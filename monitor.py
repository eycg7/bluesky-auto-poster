#!/usr/bin/env python3
"""
Monitor script to check posting statistics
"""

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

def get_statistics():
    db_path = Path('data/posted_images.db')
    if not db_path.exists():
        print("No database found. No posts yet.")
        return
    
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    # Total posts
    cursor.execute("SELECT COUNT(*) FROM posted_images WHERE status = 'success'")
    total_success = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM posted_images WHERE status = 'failed'")
    total_failed = cursor.fetchone()[0]
    
    # Recent posts (last 24 hours)
    yesterday = datetime.now() - timedelta(days=1)
    cursor.execute(
        "SELECT COUNT(*) FROM posted_images WHERE status = 'success' AND posted_at > ?",
        (yesterday,)
    )
    recent_success = cursor.fetchone()[0]
    
    # Last post
    cursor.execute(
        "SELECT file_name, posted_at FROM posted_images WHERE status = 'success' ORDER BY posted_at DESC LIMIT 1"
    )
    last_post = cursor.fetchone()
    
    # Failed posts details
    cursor.execute(
        "SELECT file_name, error_message, posted_at FROM posted_images WHERE status = 'failed' ORDER BY posted_at DESC LIMIT 5"
    )
    recent_failures = cursor.fetchall()
    
    conn.close()
    
    # Print statistics
    print("\n" + "="*50)
    print("BLUESKY AUTO POSTER - STATISTICS")
    print("="*50)
    
    print(f"\n📊 OVERALL STATISTICS")
    print(f"  • Total successful posts: {total_success}")
    print(f"  • Total failed posts: {total_failed}")
    print(f"  • Success rate: {(total_success/(total_success+total_failed)*100 if total_success+total_failed > 0 else 0):.1f}%")
    
    print(f"\n📈 LAST 24 HOURS")
    print(f"  • Posts in last 24h: {recent_success}")
    
    if last_post:
        print(f"\n📝 LAST SUCCESSFUL POST")
        print(f"  • File: {last_post[0]}")
        print(f"  • Time: {last_post[1]}")
    
    if recent_failures:
        print(f"\n⚠️  RECENT FAILURES")
        for failure in recent_failures:
            print(f"  • {failure[0]}: {failure[1][:50]}...")
    
    print("\n" + "="*50)

if __name__ == "__main__":
    get_statistics()