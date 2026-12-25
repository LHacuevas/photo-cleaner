import { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { Bookmark, Folder, FolderOpen, HardDrive, Image, Star, Trash2, Loader } from 'lucide-react';
import { apiErrorMessage, foldersAPI } from '../services/api';
import { useToast } from '../components/Toast';
import FolderBrowser from '../components/FolderBrowser';
import { readReviewPosition } from '../utils/reviewPosition';
import './Home.css';

function Home() {
  const navigate = useNavigate();
  const toast = useToast();
  const [folderPath, setFolderPath] = useState('');
  const [recursive, setRecursive] = useState(false);
  const [folders, setFolders] = useState([]);
  const [loading, setLoading] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [browsing, setBrowsing] = useState(false);

  useEffect(() => {
    const loadFolders = async () => {
      try {
        setLoading(true);
        const response = await foldersAPI.list();
        setFolders(response.data);
      } catch (error) {
        console.error('Error loading folders:', error);
        // Usually the backend is not running: say so right away, not on the first scan
        toast.error(apiErrorMessage(error, 'Error loading projects'));
      } finally {
        setLoading(false);
      }
    };
    loadFolders();
  }, [toast]);

  const handleScanFolder = async () => {
    if (scanning) {
      return; // Enter pressed again while a scan is running
    }
    if (!folderPath.trim()) {
      toast.info('Enter a folder path');
      return;
    }

    try {
      setScanning(true);
      const response = await foldersAPI.scan(folderPath, recursive);
      
      const analysisNote = response.data.analysis_task_id
        ? '\n\nDates, camera info and duplicate detection are being computed in the background.'
        : '';
      const removedNote = response.data.removed_photos
        ? `\nNo longer on disk (removed): ${response.data.removed_photos}`
        : '';
      toast.success(`Folder scanned\nPhotos: ${response.data.total_photos}\nNew: ${response.data.new_photos}${removedNote}${analysisNote}`);
      
      // Navigate to gallery
      navigate(`/gallery/${response.data.folder_id}`);
    } catch (error) {
      console.error('Error scanning folder:', error);
      toast.error(apiErrorMessage(error, 'Error scanning folder. Check the path and try again.'));
    } finally {
      setScanning(false);
    }
  };

  const handleOpenFolder = (folderId) => {
    navigate(`/gallery/${folderId}`);
  };

  return (
    <div className="home-page">
      <div className="header">
        <h1>📸 Photo Cleaner</h1>
        <div className="header-stats">
          <span>{folders.length} projects</span>
          <button type="button" className="btn btn-secondary" onClick={() => navigate('/archive')}>
            <HardDrive size={18} />
            Archive catalog
          </button>
        </div>
      </div>

      <div className="home-content">
        <div className="hero-section">
          <h2>Organize Your Photos Like a Pro</h2>
          <p>Fast, local, and powerful photo management for massive archives</p>
        </div>

        <div className="scan-section card">
          <h3>
            <Folder size={24} />
            Start New Project
          </h3>
          <div className="scan-input-group">
            <input
              type="text"
              className="input"
              placeholder="Enter folder path (e.g., C:\Photos\Vacation2024)"
              value={folderPath}
              onChange={(e) => setFolderPath(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleScanFolder()}
            />
            <button
              className="btn btn-secondary"
              onClick={() => setBrowsing(true)}
              disabled={scanning}
            >
              <FolderOpen size={20} />
              Browse…
            </button>
            <button
              className="btn btn-primary"
              onClick={handleScanFolder}
              disabled={scanning}
            >
              {scanning ? (
                <>
                  <Loader className="animate-spin" size={20} />
                  Scanning...
                </>
              ) : (
                'Scan Folder'
              )}
            </button>
          </div>
          <label className="scan-option">
            <input
              type="checkbox"
              checked={recursive}
              onChange={(e) => setRecursive(e.target.checked)}
            />
            Include subfolders
          </label>
          <p className="hint">
            💡 The app will create subfolders: thumbs, web, cancellate (deleted), preferite (favorites)
          </p>
        </div>

        {browsing && (
          <FolderBrowser
            initialPath={folderPath}
            onClose={() => setBrowsing(false)}
            onSelect={(path) => {
              setFolderPath(path);
              setBrowsing(false);
            }}
          />
        )}

        {loading ? (
          <div className="loading-state">
            <div className="spinner"></div>
            <p>Loading projects...</p>
          </div>
        ) : folders.length > 0 ? (
          <div className="projects-section">
            <h3>Recent Projects</h3>
            <div className="projects-grid">
              {folders.map((folder) => (
                <div
                  key={folder.id}
                  className="project-card card"
                  onClick={() => handleOpenFolder(folder.id)}
                >
                  <div className="project-header">
                    <Folder size={32} />
                    <h4>{folder.name}</h4>
                  </div>
                  <div className="project-stats">
                    <div className="stat">
                      <Image size={16} />
                      <span>{folder.total_photos} photos</span>
                    </div>
                    {(() => {
                      const position = readReviewPosition(folder.id);
                      return position && folder.total_photos > 0 && (
                        <div className="stat" title="Where you left off reviewing (opening the folder resumes there)">
                          <Bookmark size={16} />
                          <span>
                            At {Math.min(position.index + 1, folder.total_photos)} / {folder.total_photos}
                          </span>
                        </div>
                      );
                    })()}
                    <div className="stat">
                      <Star size={16} />
                      <span>{folder.favorites_count || 0} favorites</span>
                    </div>
                    <div className="stat">
                      <Trash2 size={16} />
                      <span>{folder.deleted_count || 0} deleted</span>
                    </div>
                  </div>
                  <div className="project-path">{folder.path}</div>
                </div>
              ))}
            </div>
          </div>
        ) : (
          <div className="empty-state card">
            <Folder size={64} opacity={0.3} />
            <h3>No Projects Yet</h3>
            <p>Start by scanning a folder containing your photos</p>
          </div>
        )}

        <div className="features-grid">
          <div className="feature-card">
            <div className="feature-icon">⚡</div>
            <h4>Lightning Fast</h4>
            <p>Handle 50,000+ photos with smooth navigation</p>
          </div>
          <div className="feature-card">
            <div className="feature-icon">🔍</div>
            <h4>Smart Detection</h4>
            <p>Find duplicates and similar photos automatically</p>
          </div>
          <div className="feature-card">
            <div className="feature-icon">⭐</div>
            <h4>Non-Destructive</h4>
            <p>Nothing is permanently deleted until you want it</p>
          </div>
          <div className="feature-card">
            <div className="feature-icon">🌐</div>
            <h4>Web Optimization</h4>
            <p>Generate lightweight versions for sharing</p>
          </div>
        </div>
      </div>
    </div>
  );
}

export default Home;
