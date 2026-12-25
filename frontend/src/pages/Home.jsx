import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Bookmark, Folder, FolderOpen, HardDrive, HardDriveUpload, Image, RefreshCw, Star, Trash2, Loader, X } from 'lucide-react';
import { apiErrorMessage, catalogAPI, foldersAPI } from '../services/api';
import { useToast } from '../components/Toast';
import FolderBrowser from '../components/FolderBrowser';
import NewPhotosNotice from '../components/NewPhotosNotice';
import ProjectBackupDialog from '../components/ProjectBackupDialog';
import ProjectBackupState, { backupClass } from '../components/ProjectBackupState';
import ProjectSizes from '../components/ProjectSizes';
import useBackgroundTask from '../hooks/useBackgroundTask';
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
  const [sending, setSending] = useState(null);   // project being sent to the backup disks
  const check = useBackgroundTask();              // comparing every project with the backup disks
  const { setTaskId: setCheckId } = check;

  useEffect(() => {
    const loadFolders = async () => {
      try {
        setLoading(true);
        const response = await foldersAPI.list();
        setFolders(response.data);
      } catch (error) {
        console.error('Error al cargar las carpetas:', error);
        // Usually the backend is not running: say so right away, not on the first scan
        toast.error(apiErrorMessage(error, 'No se han podido cargar los proyectos'));
      } finally {
        setLoading(false);
      }
    };
    loadFolders();
  }, [toast]);

  // The cards again, without the loading screen: how much of each project is on the disks may have changed
  const refreshFolders = useCallback(async () => {
    try {
      setFolders((await foldersAPI.list()).data);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se han podido cargar los proyectos'));
    }
  }, [toast]);

  const handleCheckBackups = async () => {
    try {
      setCheckId((await catalogAPI.projectCheck()).data.task_id);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se han podido comprobar los backups'));
    }
  };

  useEffect(() => {
    if (check.status === 'completed' && check.result) {
      refreshFolders();
      if (check.result.errors.length > 0) {
        toast.error(`No se han podido comprobar todos los proyectos\n${check.result.errors.join('\n')}`);
      }
    }
  }, [check.status, check.result, refreshFolders, toast]);

  useEffect(() => {
    if (check.error) {
      toast.error(`No se han podido comprobar los backups\n${check.error}`);
    }
  }, [check.error, toast]);

  const handleScanFolder = async () => {
    if (scanning) {
      return; // Enter pressed again while a scan is running
    }
    if (!folderPath.trim()) {
      toast.info('Escribe la ruta de una carpeta');
      return;
    }

    try {
      setScanning(true);
      const response = await foldersAPI.scan(folderPath, recursive);
      
      const analysisNote = response.data.analysis_task_id
        ? '\n\nLas fechas, los datos de la cámara y los duplicados se están calculando en segundo plano.'
        : '';
      const removedNote = response.data.removed_photos
        ? `\nYa no están en el disco (quitadas): ${response.data.removed_photos}`
        : '';
      toast.success(`Carpeta escaneada\nFotos: ${response.data.total_photos}\nNuevas: ${response.data.new_photos}${removedNote}${analysisNote}`);
      
      // Navigate to gallery
      navigate(`/gallery/${response.data.folder_id}`);
    } catch (error) {
      console.error('Error al escanear la carpeta:', error);
      toast.error(apiErrorMessage(error, 'No se ha podido escanear la carpeta. Comprueba la ruta y vuelve a intentarlo.'));
    } finally {
      setScanning(false);
    }
  };

  const handleHideFolder = async (folder) => {
    if (!window.confirm(`¿Quitar «${folder.name}» de la lista de proyectos?\n\n`
      + 'No se borra ningún archivo, ni del PC ni de los discos de backup. '
      + 'Si vuelves a escanear la carpeta, el proyecto reaparece con sus favoritas y descartes.')) {
      return;
    }
    try {
      await foldersAPI.hide(folder.id);
      toast.success(`«${folder.name}» ya no está en la lista\nPara recuperarlo, escanea otra vez ${folder.path}`);
      refreshFolders();
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se ha podido quitar el proyecto de la lista'));
    }
  };

  const handleOpenFolder = (folderId) => {
    navigate(`/gallery/${folderId}`);
  };

  return (
    <div className="home-page">
      <div className="header">
        <h1 className="app-title">
          <img src="/icon.svg" alt="" width="40" height="40" />
          Photo Cleaner
        </h1>
        <div className="header-stats">
          <span>{folders.length} proyectos</span>
          <button type="button" className="btn btn-secondary" onClick={() => navigate('/archive')}>
            <HardDrive size={18} />
            Catálogo del archivo
          </button>
        </div>
      </div>

      <div className="home-content">
        <div className="hero-section">
          <h2>Organiza tus fotos como un profesional</h2>
          <p>Gestión de fotos rápida, local y potente para archivos enormes</p>
        </div>

        <div className="scan-section card">
          <h3>
            <Folder size={24} />
            Empezar un proyecto nuevo
          </h3>
          <div className="scan-input-group">
            <input
              type="text"
              className="input"
              placeholder="Escribe la ruta de la carpeta (p. ej., C:\Fotos\Vacaciones2024)"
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
              Examinar…
            </button>
            <button
              className="btn btn-primary"
              onClick={handleScanFolder}
              disabled={scanning}
            >
              {scanning ? (
                <>
                  <Loader className="animate-spin" size={20} />
                  Escaneando…
                </>
              ) : (
                'Escanear carpeta'
              )}
            </button>
          </div>
          <label className="scan-option">
            <input
              type="checkbox"
              checked={recursive}
              onChange={(e) => setRecursive(e.target.checked)}
            />
            Incluir subcarpetas
          </label>
          <p className="hint">
            💡 La aplicación creará estas subcarpetas: thumbs (miniaturas), web, cancellate (borradas), preferite (favoritas)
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

        {sending && (
          <ProjectBackupDialog
            folderId={sending.id}
            name={sending.name}
            onClose={() => {
              setSending(null);
              refreshFolders();
            }}
          />
        )}

        {loading ? (
          <div className="loading-state">
            <div className="spinner"></div>
            <p>Cargando proyectos…</p>
          </div>
        ) : folders.length > 0 ? (
          <div className="projects-section">
            <div className="projects-head">
              <h3>Proyectos recientes</h3>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={handleCheckBackups}
                disabled={check.isRunning}
                title="Compara todos los proyectos con los discos de backup. No copia nada; la primera vez tarda, porque lee los proyectos enteros"
              >
                <RefreshCw className={check.isRunning ? 'animate-spin' : ''} size={16} />
                {check.isRunning ? `Comprobando los backups… ${check.progress}%` : 'Comprobar los backups'}
              </button>
            </div>
            <div className="projects-grid">
              {folders.map((folder) => (
                <div
                  key={folder.id}
                  className={`project-card card ${backupClass(folder.backup)}`}
                  onClick={() => handleOpenFolder(folder.id)}
                >
                  <div className="project-header">
                    <Folder size={32} />
                    <h4>{folder.name}</h4>
                    <button
                      type="button"
                      className="project-hide"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleHideFolder(folder);
                      }}
                      title="Quitar de la lista (no borra ningún archivo)"
                      aria-label={`Quitar «${folder.name}» de la lista`}
                    >
                      <X size={18} />
                    </button>
                  </div>
                  <div className="project-stats">
                    <div className="stat">
                      <Image size={16} />
                      <span>{folder.total_photos} fotos</span>
                    </div>
                    {(() => {
                      const position = readReviewPosition(folder.id);
                      return position && folder.total_photos > 0 && (
                        <div className="stat" title="Por dónde ibas revisando (al abrir la carpeta sigue ahí)">
                          <Bookmark size={16} />
                          <span>
                            Por la {Math.min(position.index + 1, folder.total_photos)} / {folder.total_photos}
                          </span>
                        </div>
                      );
                    })()}
                    <div className="stat">
                      <Star size={16} />
                      <span>{folder.favorites_count || 0} favoritas</span>
                    </div>
                    <div className="stat">
                      <Trash2 size={16} />
                      <span>{folder.deleted_count || 0} borradas</span>
                    </div>
                  </div>
                  <NewPhotosNotice folderId={folder.id} className="project-new" onUpdated={refreshFolders} />
                  <ProjectSizes folderId={folder.id} />
                  <ProjectBackupState backup={folder.backup} />
                  <button
                    type="button"
                    className="btn btn-secondary project-send"
                    onClick={(e) => {
                      e.stopPropagation();
                      setSending(folder);
                    }}
                    title="Copiar este proyecto a los discos de backup"
                  >
                    <HardDriveUpload size={16} />
                    Enviar a los backups
                  </button>
                  <div className="project-path">{folder.path}</div>
                </div>
              ))}
            </div>
          </div>
        ) : (
          <div className="empty-state card">
            <Folder size={64} opacity={0.3} />
            <h3>Todavía no hay proyectos</h3>
            <p>Empieza escaneando una carpeta que tenga fotos</p>
          </div>
        )}

        <div className="features-grid">
          <div className="feature-card">
            <div className="feature-icon">⚡</div>
            <h4>Rapidísimo</h4>
            <p>Más de 50.000 fotos con una navegación fluida</p>
          </div>
          <div className="feature-card">
            <div className="feature-icon">🔍</div>
            <h4>Detección inteligente</h4>
            <p>Encuentra solo los duplicados y las fotos parecidas</p>
          </div>
          <div className="feature-card">
            <div className="feature-icon">⭐</div>
            <h4>No destructivo</h4>
            <p>No se borra nada definitivamente hasta que tú quieras</p>
          </div>
          <div className="feature-card">
            <div className="feature-icon">🌐</div>
            <h4>Versiones web</h4>
            <p>Genera versiones ligeras para compartir</p>
          </div>
        </div>
      </div>
    </div>
  );
}

export default Home;
