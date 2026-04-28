// app.js

class NewsDashboard {
    constructor() {
        this.posts = [];
        this.lastPostId = 0;
        this.sources = new Set();
        this.filters = {
            source: '',
            type: '',
            search: ''
        };

        this.init();
    }

    init() {
        this.bindEvents();
        this.loadPosts();
        this.startAutoRefresh();
    }

    bindEvents() {
        // Filter events
        document.getElementById('source-filter').addEventListener('change', (e) => {
            this.filters.source = e.target.value;
            this.renderPosts();
        });

        document.getElementById('type-filter').addEventListener('change', (e) => {
            this.filters.type = e.target.value;
            this.renderPosts();
        });

        document.getElementById('search-input').addEventListener('input', (e) => {
            this.filters.search = e.target.value.toLowerCase();
            this.renderPosts();
        });
    }

    async loadPosts() {
        try {
            const response = await fetch('/api/posts');
            const posts = await response.json();
            this.posts = posts;
            this.updateLastPostId();
            this.updateSources();
            this.updateStats();
            this.renderPosts();
            this.hideLoading();
        } catch (error) {
            console.error('Error loading posts:', error);
            this.showError('Failed to load posts');
        }
    }

    async checkForNewPosts() {
        if (this.lastPostId === 0) return;

        try {
            const response = await fetch(`/api/posts/${this.lastPostId}`);
            const newPosts = await response.json();

            if (newPosts.length > 0) {
                // Add new posts to the beginning
                this.posts.unshift(...newPosts);
                this.updateLastPostId();
                this.updateSources();
                this.updateStats();

                // Mark new posts and render
                newPosts.forEach(post => post.isNew = true);
                this.renderPosts();

                // Show notification
                this.showNotification(`Found ${newPosts.length} new post(s)!`);
            }
        } catch (error) {
            console.error('Error checking for new posts:', error);
        }
    }

    updateLastPostId() {
        if (this.posts.length > 0) {
            this.lastPostId = Math.max(...this.posts.map(p => p.id));
        }
    }

    updateSources() {
        this.sources = new Set(this.posts.map(p => p.source));
        this.renderSourceFilter();
    }

    updateStats() {
        const totalPosts = this.posts.length;
        const today = new Date().toDateString();
        const newToday = this.posts.filter(p => {
            const postDate = new Date(p.scraped_at).toDateString();
            return postDate === today;
        }).length;

        document.getElementById('total-posts').textContent = totalPosts.toLocaleString();
        document.getElementById('new-posts').textContent = newToday;
    }

    renderSourceFilter() {
        const sourceFilter = document.getElementById('source-filter');
        const currentValue = sourceFilter.value;

        // Clear existing options except "All Sources"
        sourceFilter.innerHTML = '<option value="">All Sources</option>';

        // Add source options
        Array.from(this.sources).sort().forEach(source => {
            const option = document.createElement('option');
            option.value = source;
            option.textContent = source;
            sourceFilter.appendChild(option);
        });

        // Restore selected value if it still exists
        if (currentValue && this.sources.has(currentValue)) {
            sourceFilter.value = currentValue;
        }
    }

    renderPosts() {
        const postsList = document.getElementById('posts-list');
        const filteredPosts = this.filterPosts();

        postsList.innerHTML = '';

        if (filteredPosts.length === 0) {
            postsList.innerHTML = '<div class="no-posts">No posts found matching your filters.</div>';
            return;
        }

        filteredPosts.forEach((post, index) => {
            const postElement = this.createPostElement(post, index);
            postsList.appendChild(postElement);
        });
    }

    filterPosts() {
        return this.posts.filter(post => {
            // Source filter
            if (this.filters.source && post.source !== this.filters.source) {
                return false;
            }

            // Type filter
            if (this.filters.type && post.source_type !== this.filters.type) {
                return false;
            }

            // Search filter
            if (this.filters.search) {
                const searchText = `${post.text} ${post.source}`.toLowerCase();
                if (!searchText.includes(this.filters.search)) {
                    return false;
                }
            }

            return true;
        });
    }

    createPostElement(post, index) {
        const postDiv = document.createElement('div');
        postDiv.className = `post-item ${post.isNew ? 'new-post' : ''}`;
        postDiv.style.animationDelay = `${index * 0.1}s`;

        const publishedDate = post.published_at ? new Date(post.published_at) : null;
        const scrapedDate = new Date(post.scraped_at);

        postDiv.innerHTML = `
            <div class="post-header">
                <div class="post-source">
                    <span class="source-badge ${post.source_type || 'news'}">${post.source_type || 'news'}</span>
                    <span class="source-name">${post.source}</span>
                </div>
                <span class="post-date">
                    <i class="fas fa-clock"></i>
                    ${publishedDate ? this.formatDate(publishedDate) : this.formatDate(scrapedDate)}
                </span>
            </div>
            <div class="post-content">
                <div class="post-text">${this.truncateText(post.text, 300)}</div>
                <a href="${post.url}" class="post-url" target="_blank">
                    <i class="fas fa-external-link-alt"></i>
                    Read full article
                </a>
            </div>
            <div class="post-meta">
                <span class="meta-item">
                    <i class="fas fa-robot"></i>
                    Scraped ${this.formatDate(scrapedDate)}
                </span>
                ${post.language ? `<span class="meta-item"><i class="fas fa-language"></i> ${post.language}</span>` : ''}
                ${post.is_processed ? '<span class="meta-item"><i class="fas fa-check-circle"></i> Processed</span>' : ''}
            </div>
        `;

        return postDiv;
    }

    truncateText(text, maxLength) {
        if (!text) return '';
        if (text.length <= maxLength) return text;
        return text.substring(0, maxLength) + '...';
    }

    formatDate(date) {
        const now = new Date();
        const diffMs = now - date;
        const diffHours = diffMs / (1000 * 60 * 60);
        const diffDays = diffMs / (1000 * 60 * 60 * 24);

        if (diffHours < 1) {
            const diffMins = Math.floor(diffMs / (1000 * 60));
            return `${diffMins} minute${diffMins !== 1 ? 's' : ''} ago`;
        } else if (diffHours < 24) {
            const hours = Math.floor(diffHours);
            return `${hours} hour${hours !== 1 ? 's' : ''} ago`;
        } else if (diffDays < 7) {
            const days = Math.floor(diffDays);
            return `${days} day${days !== 1 ? 's' : ''} ago`;
        } else {
            return date.toLocaleDateString('en-US', {
                year: 'numeric',
                month: 'short',
                day: 'numeric',
                hour: '2-digit',
                minute: '2-digit'
            });
        }
    }

    startAutoRefresh() {
        // Check for new posts every 30 seconds
        setInterval(() => {
            this.checkForNewPosts();
        }, 30000);
    }

    showNotification(message) {
        // Create notification element
        const notification = document.createElement('div');
        notification.className = 'notification';
        notification.textContent = message;

        // Add to page
        document.body.appendChild(notification);

        // Remove after 5 seconds
        setTimeout(() => {
            notification.remove();
        }, 5000);
    }

    hideLoading() {
        const loading = document.getElementById('loading');
        if (loading) {
            loading.style.display = 'none';
        }
    }

    showError(message) {
        const postsList = document.getElementById('posts-list');
        postsList.innerHTML = `<div class="error">${message}</div>`;
        this.hideLoading();
    }
}

// Initialize the dashboard when the page loads
document.addEventListener('DOMContentLoaded', () => {
    new NewsDashboard();
});