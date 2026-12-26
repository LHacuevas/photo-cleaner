import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, HardDriveUpload, Image } from 'lucide-react';
import { apiErrorMessage, catalogAPI, catalogImages } from '../services/api';
import { useToast } from '../components/Toast';
import ProjectBackupDialog from '../components/ProjectBackupDialog';
import { HeavyVideos, ReviewVideos } from '../components/VideoReduction';
import useBackgroundTask from '../hooks/useBackgroundTask';
import { formatFileSize } from '../utils/format';
import './Archive.css';
import './ArchiveCompare.css';
import '../components/CatalogDialogs.css';
import '../components/CatalogPhotoCompare.css';
import './ArchiveVideos.css';

const videos = (count) => `${count.toLocaleString()} ${count === 1 ? 'vídeo' : 'vídeos'}`;

// The heavy videos of a project, reduced and chosen before sending it to the backup disks
function ProjectVideos() {
  const { folderId } = useParams();
  const navigate = useNavigate();
  const toast = useToast();
  const task = useBackgroundTask();
  const [found, setFound] = useState(null);        // null: still looking
  const [leftAlone, setLeftAlone] = useState({ live: 0, hdr: 0 });
  const [overview, setOverview] = useState(null);
  const [error, setError] = useState(null);
  const [sending, setSending] = useState(false);
  // Decided in this visit: a refresh asked for before a choice was saved must not bring it back
  const decided = useRef(new Set());

  const dropDecided = (data) => data && {
    ...data, pending: data.pending.filter((v) => !decided.current.has(v.original_sha256)),
  };
  const loadOverview = useCallback(() => (
    catalogAPI.projectVideos(folderId)
      .then((response) => setOverview(dropDecided(response.data)))
      .catch((err) => setError(apiErrorMessage(err, 'No se pueden cargar los vídeos del proyecto')))
  ), [folderId]);
  const find = useCallback(() => {
    setFound(null);
    return catalogAPI.projectVideoCandidates(folderId)
      .then((response) => {
        setFound(response.data.videos);
        setLeftAlone(response.data.left_alone);
      })
      .catch((err) => setError(apiErrorMessage(err, 'No se pueden buscar los vídeos')));
  }, [folderId]);

  useEffect(() => {
    loadOverview();
    find();
  }, [loadOverview, find]);

  // Also after stopping it: the ones already made are there to review
  useEffect(() => {
    if (['completed', 'failed', 'cancelled'].includes(task.status)) {
      loadOverview();
      find();
    }
  }, [task.status, loadOverview, find]);

  const start = async (shas) => {
    try {
      const response = await catalogAPI.reduceProjectVideos(Number(folderId), shas);
      task.setTaskId(response.data.task_id);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'No se puede empezar a reducir'));
    }
  };

  const keepAsIs = async (shas) => {
    try {
      await catalogAPI.keepProjectVideos(Number(folderId), shas);
      setFound((current) => current && current.filter((v) => !shas.includes(v.sha256)));
      loadOverview();
    } catch (err) {
      toast.error(apiErrorMessage(err, 'No se puede guardar la elección'));
    }
  };
  const offerAgain = async (sha) => {
    try {
      await catalogAPI.offerProjectVideoAgain(Number(folderId), sha);
      decided.current.delete(sha);   // it may be reduced, and reviewed, in this same visit
      loadOverview();
      find();
    } catch (err) {
      toast.error(apiErrorMessage(err, 'No se puede volver a ofrecer el vídeo'));
    }
  };

  const decide = (video, keep) => catalogAPI.decideProjectVideo(Number(folderId), video.original_sha256, keep);
  const acceptAll = async (pending) => {
    const accepted = [];
    try {
      for (const video of pending) {
        await decide(video, 'reduced');
        accepted.push(video.original_sha256);
      }
    } catch (err) {
      return { accepted, error: err };
    }
    return { accepted };
  };
  const onDecided = useCallback((shas) => {
    shas.forEach((sha) => decided.current.add(sha));
    setOverview(dropDecided);
    loadOverview();
  }, [loadOverview]);

  const notOffered = [
    leftAlone.live > 0 && `${videos(leftAlone.live)} de Live Photos (van unidos a su foto)`,
    leftAlone.hdr > 0 && `${videos(leftAlone.hdr)} HDR (perderían color)`,
  ].filter(Boolean).join(' y ');
  const aside = overview?.set_aside;

  return (
    <div className="archive-page archive-wide">
      {sending && (
        <ProjectBackupDialog
          folderId={Number(folderId)}
          name={overview?.name || 'este proyecto'}
          onClose={() => setSending(false)}
        />
      )}
      <div className="header">
        <div className="archive-title">
          <button type="button" className="btn btn-secondary archive-back" onClick={() => navigate('/')} aria-label="Volver al inicio">
            <ArrowLeft size={18} />
          </button>
          <h1>Reducir vídeos{overview && ` de «${overview.name}»`}</h1>
        </div>
        <div className="archive-title">
          <button type="button" className="btn btn-secondary" onClick={() => navigate(`/gallery/${folderId}`)}>
            <Image size={18} /> Galería
          </button>
          <button type="button" className="btn btn-primary" disabled={!overview || task.isRunning} onClick={() => setSending(true)}>
            <HardDriveUpload size={18} /> Enviar a los backups
          </button>
        </div>
      </div>
      <div className="archive-content">
        {error && <p className="dialog-warn-text">{error}</p>}
        <section className="videos-section">
          <h2><span className="videos-step">1</span> Vídeos pesados del proyecto</h2>
          <p className="archive-muted">
            Se reducen en este PC (H.265 con la gráfica Intel). El proyecto no cambia hasta que elijas, vídeo a vídeo.
            Si alguno ya es el que quieres, márcalo y déjalo como está: no se te volverá a ofrecer.
          </p>
          {!found && !error && !task.isRunning && <p className="archive-muted">Leyendo los vídeos…</p>}
          <HeavyVideos found={found} task={task} onStart={start} onKeep={keepAsIs} emptyText="En este proyecto no quedan vídeos por reducir." />
          {found && notOffered && <p className="archive-muted">No se ofrecen: {notOffered}.</p>}
          {overview?.kept.length > 0 && (
            <details className="videos-kept">
              <summary className="archive-muted">{videos(overview.kept.length)} que has dejado como {overview.kept.length === 1 ? 'está' : 'están'}</summary>
              {overview.kept.map((v) => (
                <div key={v.original_sha256} className="archive-muted">
                  {v.rel_path} · {formatFileSize(v.original_size)}{' '}
                  <button type="button" className="archive-chip" disabled={task.isRunning} onClick={() => offerAgain(v.original_sha256)}>
                    Volver a ofrecerlo
                  </button>
                </div>
              ))}
            </details>
          )}
        </section>

        {overview && (
          <ReviewVideos
            pending={overview.pending}
            decide={decide}
            acceptAll={acceptAll}
            originalUrl={(video) => catalogImages.projectVideo(folderId, video.original_sha256)}
            place={() => ''}
            deleteText={'El reducido se borra de este PC. El original se mueve a la carpeta cancellate del proyecto, '
              + 'no se envía a los backups y, si algún disco ya lo tiene, irá a su _papelera la próxima vez que pongas los '
              + 'cambios en los discos.'}
            missingText="El original ya no está en la carpeta del proyecto"
            onDecided={onDecided}
          />
        )}

        {aside?.videos > 0 && (
          <section className="videos-section">
            <strong>Originales sustituidos: {videos(aside.videos)}, {formatFileSize(aside.bytes)}</strong>
            <div className="archive-muted">
              Están en <code>cancellate\_originales_reemplazados</code>, dentro del proyecto, y no se envían a los backups.
              Borra esa carpeta a mano cuando estés conforme con los reducidos: es entonces cuando se libera el espacio.
            </div>
          </section>
        )}
        {overview?.failed.length > 0 && (
          <details className="videos-section">
            <summary className="dialog-warn-text">{videos(overview.failed.length)} sin reducir por un error</summary>
            {overview.failed.map((v) => (
              <div key={v.original_sha256} className="archive-muted">{v.rel_path} — {v.error}</div>
            ))}
          </details>
        )}
      </div>
    </div>
  );
}

export default ProjectVideos;
