import { lazy, Suspense } from 'react';
import { BrowserRouter as Router, Routes, Route } from 'react-router-dom';
import Home from './pages/Home';
import Gallery from './pages/Gallery';
import Compare from './pages/Compare';
import ProjectVideos from './pages/ProjectVideos';
import ProjectInBackup from './pages/ProjectInBackup';
import Archive from './pages/Archive';
import ArchiveCompare from './pages/ArchiveCompare';
import ArchiveVideos from './pages/ArchiveVideos';
import ArchiveFolder from './pages/ArchiveFolder';
import ArchiveCleanup from './pages/ArchiveCleanup';
import ArchiveFavorites from './pages/ArchiveFavorites';
import ArchiveRescue from './pages/ArchiveRescue';
import ArchiveReview, { ArchiveSimilar } from './pages/ArchiveReview';
import ErrorBoundary from './components/ErrorBoundary';
import KeyboardShortcuts from './components/KeyboardShortcuts';
import { ToastProvider } from './components/Toast';
import './App.css';

// Leaflet is only downloaded when the map is opened
const MapView = lazy(() => import('./pages/MapView'));

function App() {
  return (
    <Router>
      <ToastProvider>
        <div className="App">
          <KeyboardShortcuts />
          <ErrorBoundary>
            <Routes>
              <Route path="/" element={<Home />} />
              <Route path="/gallery/:folderId" element={<Gallery />} />
              <Route path="/compare/:folderId" element={<Compare />} />
              <Route path="/videos/:folderId" element={<ProjectVideos />} />
              <Route path="/in-backup/:folderId" element={<ProjectInBackup />} />
              <Route path="/archive" element={<Archive />} />
              <Route path="/archive/compare" element={<ArchiveCompare />} />
              <Route path="/archive/videos" element={<ArchiveVideos />} />
              <Route path="/archive/folder" element={<ArchiveFolder />} />
              <Route path="/archive/cleanup" element={<ArchiveCleanup />} />
              <Route path="/archive/favorites" element={<ArchiveFavorites />} />
              <Route path="/archive/rescue" element={<ArchiveRescue />} />
              <Route path="/archive/review" element={<ArchiveReview />} />
              <Route path="/archive/similar" element={<ArchiveSimilar />} />
              <Route
                path="/map/:folderId"
                element={(
                  <Suspense fallback={<div className="gallery-loading"><div className="spinner"></div></div>}>
                    <MapView />
                  </Suspense>
                )}
              />
            </Routes>
          </ErrorBoundary>
        </div>
      </ToastProvider>
    </Router>
  );
}

export default App;
