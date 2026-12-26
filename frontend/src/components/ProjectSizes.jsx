import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { catalogAPI, foldersAPI } from '../services/api';
import { formatFileSize } from '../utils/format';
import { isWhatsApp } from '../utils/videos';

const KINDS = [
  ['originals', 'Fotos originales'],
  ['videos', 'Vídeos'],
  ['others', 'Otros archivos'],
  ['web', 'Pequeñas (web)'],
  ['thumbs', 'Miniaturas'],
  ['favorites', 'Copias de favoritas'],
  ['discarded', 'Borradas'],
];

// Opens the page to reduce the videos, and says how many are left to deal with: green when there are none
function ReduceButton({ folderId }) {
  const navigate = useNavigate();
  const [left, setLeft] = useState(null);   // null: not known (yet)

  useEffect(() => {
    let current = true;
    Promise.all([catalogAPI.projectVideos(folderId), catalogAPI.projectVideoCandidates(folderId)])
      .then(([overview, candidates]) => current && setLeft({
        heavy: candidates.data.videos.filter((v) => !isWhatsApp(v.rel_path)).length,   // that page hides those
        pending: overview.data.pending.length,
      }))
      .catch(() => {});   // the button works all the same
    return () => {
      current = false;
    };
  }, [folderId]);

  const total = left && left.heavy + left.pending;
  const title = !left ? 'Reducir los vídeos pesados antes de enviar el proyecto a los backups'
    : total === 0 ? 'No queda ningún vídeo pesado por reducir ni por elegir'
      : [
        left.heavy > 0 && `${left.heavy.toLocaleString()} sin reducir`,
        left.pending > 0 && `${left.pending.toLocaleString()} ya reducidos, a falta de elegir`,
      ].filter(Boolean).join(' · ');
  return (
    <button
      type="button"
      className={`archive-chip project-reduce ${total === 0 ? 'project-reduce-done' : ''}`}
      title={title}
      onClick={(e) => {
        e.stopPropagation();
        navigate(`/videos/${folderId}`);
      }}
    >
      {!left ? 'Reducir' : total === 0 ? '✓ 0 por reducir' : `${total.toLocaleString()} por reducir`}
    </button>
  );
}

// On a project's card: what each kind of file takes on the PC. Measured on its own, after the
// card is shown, because the whole folder has to be listed.
function ProjectSizes({ folderId }) {
  const [measured, setMeasured] = useState(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let current = true;
    foldersAPI.sizes(folderId)
      .then((response) => current && setMeasured(response.data))
      .catch(() => current && setFailed(true));
    return () => {
      current = false;
    };
  }, [folderId]);

  if (failed) {
    return <div className="project-sizes-note">No se ha podido calcular el tamaño</div>;
  }
  if (!measured) {
    return <div className="project-sizes-note">Calculando el tamaño…</div>;
  }
  if (!measured.available) {
    return <div className="project-sizes-note">La carpeta no está en el PC ahora mismo</div>;
  }
  return (
    <dl className="project-sizes">
      {KINDS.filter(([kind]) => measured.sizes[kind].files > 0).map(([kind, label]) => {
        const { files, bytes } = measured.sizes[kind];
        return (
          <div key={kind} title={`${files.toLocaleString()} ${files === 1 ? 'archivo' : 'archivos'}`}>
            <dt>
              {label}
              {kind === 'videos' && <ReduceButton folderId={folderId} />}
            </dt>
            <dd>{bytes > 0 ? formatFileSize(bytes) : '0 B'}</dd>
          </div>
        );
      })}
      <div className="project-sizes-total">
        <dt>Total</dt>
        <dd>{measured.total > 0 ? formatFileSize(measured.total) : '0 B'}</dd>
      </div>
    </dl>
  );
}

export default ProjectSizes;
