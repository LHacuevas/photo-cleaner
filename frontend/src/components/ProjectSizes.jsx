import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { foldersAPI } from '../services/api';
import { formatFileSize } from '../utils/format';

const KINDS = [
  ['originals', 'Fotos originales'],
  ['videos', 'Vídeos'],
  ['others', 'Otros archivos'],
  ['web', 'Pequeñas (web)'],
  ['thumbs', 'Miniaturas'],
  ['favorites', 'Copias de favoritas'],
  ['discarded', 'Borradas'],
];

// On a project's card: what each kind of file takes on the PC. Measured on its own, after the
// card is shown, because the whole folder has to be listed.
function ProjectSizes({ folderId }) {
  const navigate = useNavigate();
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
              {kind === 'videos' && (
                <button
                  type="button"
                  className="archive-chip project-reduce"
                  title="Reducir los vídeos pesados antes de enviar el proyecto a los backups"
                  onClick={(e) => {
                    e.stopPropagation();
                    navigate(`/videos/${folderId}`);
                  }}
                >
                  Reducir
                </button>
              )}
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
