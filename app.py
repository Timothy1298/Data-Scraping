"""
app.py
------
Simple Flask web app to display scraped posts with real-time updates.
"""

from datetime import datetime
from flask import Flask, render_template, jsonify
import sys
import os

# Add current directory to path for imports
sys.path.insert(0, os.path.dirname(__file__))

from backend.database import SessionLocal, ScrapedPost

app = Flask(__name__)

@app.route('/')
def index():
    """Main page showing all posts."""
    return render_template('index.html')

@app.route('/api/posts')
def get_posts():
    """API endpoint to get all posts."""
    db = SessionLocal()
    try:
        posts = db.query(ScrapedPost).order_by(ScrapedPost.scraped_at.desc()).all()
        posts_data = []
        for post in posts:
            posts_data.append({
                'id': post.id,
                'source': post.source,
                'source_type': post.source_type,
                'text': post.text,
                'url': post.url,
                'scraped_at': post.scraped_at.isoformat() if post.scraped_at else None,
                'published_at': post.published_at.isoformat() if post.published_at else None,
                'language': post.language,
                'is_processed': post.is_processed
            })
        return jsonify(posts_data)
    finally:
        db.close()

@app.route('/api/posts/<int:since_id>')
def get_posts_since(since_id):
    """API endpoint to get posts newer than the given ID."""
    db = SessionLocal()
    try:
        posts = db.query(ScrapedPost).filter(ScrapedPost.id > since_id).order_by(ScrapedPost.scraped_at.desc()).all()
        posts_data = []
        for post in posts:
            posts_data.append({
                'id': post.id,
                'source': post.source,
                'source_type': post.source_type,
                'text': post.text,
                'url': post.url,
                'scraped_at': post.scraped_at.isoformat() if post.scraped_at else None,
                'published_at': post.published_at.isoformat() if post.published_at else None,
                'language': post.language,
                'is_processed': post.is_processed
            })
        return jsonify(posts_data)
    finally:
        db.close()

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)