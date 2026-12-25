import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeft, ImageOff, LifeBuoy, X } from 'lucide-react';
import { apiErrorMessage, catalogAPI, catalogImages } from '../services/api';
import { useToast } from '../components/Toast';
import useBackgroundTask from '../hooks/useBackgroundTask';
import { PendingChanges } from './ArchiveFolder';
import { formatFileSize } from '../utils/format';
import './Archive.css';
import './ArchiveCompare.css';
import './ArchiveFolder.css';
import './ArchiveTools.css';

const METHODS = {
  'partial+preview': (share) => `${Math.round(share * 100)}% nítida; el resto, de su vista previa pequeña (borroso)`,
  partial: (share) => `solo el ${Math.round(share * 100)}% de arriba; el resto, gris`,
  preview: () => 'solo su vista previa pequeña, ampliada',
};
const SHOWN = 400;

function size(bytes) {
  return formatFileSize(bytes) === 'N/A' ? '0 B' : formatFileSize(bytes);
}

function Thumb({ sha }) {
  const [failed, setFailed] = useState(false);
  return failed ? <ImageOff size={28} className="archive-muted" /> : (
    <img src={catalogImages.thumb(sha)} alt="" loading="lazy" onError={() => setFailed(true)} />
  );
}

// Damaged photos with no good copy: what can be saved of each, looked at one by one, then put on every disk
function ArchiveRescue() {
  const navigate = useNavigate();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const [volumes, setVolumes] = useState([]);
  const volume = searchParams.get('volume') || volumes[0]?.name;
  const path = searchParams.get('path') || '';
  const [data, setData] = useState(null);
  const [changes, setChanges] = useState(null);
  const [viewing, setViewing] = useState(null);
  const [showAll, setShowAll] = useState(false);
  const rescueTask = useBackgroundTask();
  const applyTask = useBackgroundTask();

  useEffect(() => {
    catalogAPI.volumes().then((response) => setVolumes(response.data)).catch(() => setVolumes([]));
  }, []);
  const connected = !!volumes.find((v) => v.name === volume)?.connected;

  const load = useCallback(async () => {
    if (!volume) {
      return;
    }
    try {
      const response = await catalogAPI.rescue(volume, path);
      setData(response.data);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se pueden listar las fotos dañadas'));
    }
    catalogAPI.changes().then((response) => setChanges(response.data)).catch(() => setChanges(null));
  }, [volume, path, toast]);

  useEffect(() => {
    setData(null);
    load();
  }, [load]);

  const rescueStatus = rescueTask.status;
  const rescueResult = rescueTask.result;
  useEffect(() => {
    if (rescueStatus === 'completed' && rescueResult) {
      const r = rescueResult;
      toast.success(`${r.rescued} rescatadas (${r['partial+preview']} nítidas en parte, ${r.partial} solo lo de arriba, `
        + `${r.preview} solo la vista previa); de ${r.nothing} no queda nada` + (r.failed ? `, ${r.failed} han fallado` : ''));
      load();
    } else if (rescueStatus === 'failed') {
      toast.error(rescueTask.error || 'No se han podido rescatar las fotos');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rescueStatus, rescueResult]);

  const applyStatus = applyTask.status;
  const applyResult = applyTask.result;
  useEffect(() => {
    if (applyStatus === 'completed' && applyResult) {
      const r = applyResult;
      const message = `En los discos: ${r.replaced} sustituidas, ${r.trashed} movidas a la papelera`;
      if (r.error_count) {
        toast.error(`${message}; ${r.error_count} han fallado: ${r.errors[0]?.path}: ${r.errors[0]?.error}`);
      } else {
        toast.success(message);
      }
      load();
    } else if (applyStatus === 'failed') {
      toast.error(applyTask.error || 'No se han podido aplicar los cambios');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [applyStatus, applyResult]);

  const photos = useMemo(() => data?.photos || [], [data]);
  const rescued = photos.filter((p) => ['pending', 'accepted', 'rejected'].includes(p.status) && p.rescued_sha256);
  const untried = photos.filter((p) => !p.status || p.status === 'failed').length;
  const nothing = photos.filter((p) => p.status === 'not_worth').length;
  const undecided = rescued.filter((p) => p.status === 'pending');
  const twins = photos.filter((p) => p.twin && !p.status).length;
  const shown = showAll ? rescued : rescued.slice(0, SHOWN);

  const patch = (shas, status) => setData((current) => current && {
    ...current,
    photos: current.photos.map((p) => (shas.includes(p.sha256) ? { ...p, status } : p)),
  });

  const choose = async (items, keep) => {
    const shas = items.map((p) => p.sha256);
    const before = Object.fromEntries(items.map((p) => [p.sha256, p.status]));
    patch(shas, keep ? 'accepted' : 'rejected');
    try {
      await catalogAPI.rescueChoose(shas, keep);
      catalogAPI.changes().then((response) => setChanges(response.data)).catch(() => {});
    } catch (error) {
      setData((current) => current && {
        ...current, photos: current.photos.map((p) => (p.sha256 in before ? { ...p, status: before[p.sha256] } : p)),
      });
      toast.error(apiErrorMessage(error, 'No se puede guardar la elección'));
    }
  };

  const keepTheRest = () => {
    if (window.confirm(
      `¿Quedarte con las ${undecided.length.toLocaleString()} fotos rescatadas que no has dejado fuera?\n\n`
      + 'Míralas antes: la vista previa también puede estar dañada (bloques de colores, gris). Al aplicar los cambios, '
      + 'cada una ocupa el sitio de su archivo dañado en todos los discos, y el archivo dañado se guarda en _dañados.',
    )) {
      choose(undecided, true);
    }
  };

  const startRescue = async () => {
    try {
      const response = await catalogAPI.rescueRun(volume, path);
      rescueTask.setTaskId(response.data.task_id);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se puede empezar el rescate'));
    }
  };

  const apply = async () => {
    try {
      const response = await catalogAPI.applyChanges();
      applyTask.setTaskId(response.data.task_id);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se pueden aplicar los cambios'));
    }
  };

  const current = viewing !== null ? rescued.find((p) => p.sha256 === viewing) : null;

  return (
    <div className="archive-page">
      <div className="header">
        <div className="archive-title">
          <button
            type="button"
            className="btn btn-secondary archive-back"
            onClick={() => navigate(`/archive${volume ? `?disk=${encodeURIComponent(volume)}` : ''}`)}
          >
            <ArrowLeft size={18} />
          </button>
          <div>
            <h1>Rescatar fotos dañadas</h1>
            <div className="archive-muted folder-path">{volume}: {path || 'todo el disco'}</div>
          </div>
        </div>
        <div className="archive-title">
          <button
            type="button"
            className="btn btn-primary"
            disabled={!connected || rescueTask.isRunning || !untried}
            onClick={startRescue}
            title={connected ? 'Leer del disco cada foto dañada y hacer en el PC lo que se pueda salvar de ella'
              : `Conecta «${volume}»: los archivos dañados se leen de él`}
          >
            <LifeBuoy size={18} />
            {rescueTask.isRunning ? `Rescatando… ${rescueTask.progress}%` : `Intentar rescatar ${untried.toLocaleString()}`}
          </button>
        </div>
      </div>

      <div className="archive-content">
        <PendingChanges changes={changes} applying={applyTask.isRunning} progress={applyTask.progress} onApply={apply} />

        <div className="archive-controls">
          {volumes.map((v) => (
            <button
              key={v.name}
              type="button"
              className={`archive-chip${v.name === volume ? ' active' : ''}`}
              onClick={() => setSearchParams({ volume: v.name })}
            >
              {v.name}{v.connected ? '' : ' (sin conectar)'}
            </button>
          ))}
        </div>

        <p className="archive-muted">
          Una foto cortada o con parte de los datos machacados aún se ve desde arriba hasta donde empieza el daño, y casi
          todas las cámaras guardan dentro una vista previa pequeña (160 × 120) de la foto entera. Con las dos cosas, la foto
          rescatada queda nítida arriba y borrosa abajo. <strong>Prueba antes con Reparar</strong> (en Comparar discos): si
          otro disco tiene la foto entera, es mucho mejor. Nada se decide solo: mira cada una.
        </p>

        {!data && volume && <div className="gallery-loading"><div className="spinner"></div></div>}
        {data && (
          <div className="archive-toolbar">
            <span>
              {photos.length.toLocaleString()} fotos dañadas (JPEG, PNG) · {rescued.length.toLocaleString()} rescatadas
              {' '}· {undecided.length.toLocaleString()} por mirar · de {nothing.toLocaleString()} no se ha podido salvar nada
              {untried > 0 && ` · ${untried.toLocaleString()} sin intentar`}
              {twins > 0 && <span className="rescue-twin"> · {twins.toLocaleString()} quizá tengan una copia buena en otro sitio: repáralas</span>}
            </span>
            <button type="button" className="btn btn-secondary" disabled={!undecided.length} onClick={keepTheRest}>
              Quedarme con las {undecided.length.toLocaleString()} que no he dejado fuera
            </button>
          </div>
        )}

        <div className="compare-grid folder-grid">
          {shown.map((p) => (
            <div
              key={p.sha256}
              className={`compare-card folder-card rescue-card${p.status === 'accepted' ? ' is-kept' : ''}${p.status === 'rejected' ? ' is-left' : ''}`}
              title={`${p.rel_path}\n${METHODS[p.method]?.(p.share) || ''}\n${p.error}`}
            >
              <div className="compare-thumb" role="button" tabIndex={0} onClick={() => setViewing(p.sha256)}
                onKeyDown={(e) => e.key === 'Enter' && setViewing(p.sha256)}
              >
                <Thumb sha={p.rescued_sha256} />
              </div>
              <div className="compare-card-name">{p.rel_path.split('/').pop()}</div>
              <div className="archive-muted">{METHODS[p.method]?.(p.share)}</div>
              {p.twin && <div className="rescue-twin">Quizá entera: {p.twin}</div>}
              <div className="rescue-actions">
                <button
                  type="button"
                  className={`archive-chip keep${p.status === 'accepted' ? ' active' : ''}`}
                  onClick={() => choose([p], true)}
                >
                  Quedármela
                </button>
                <button
                  type="button"
                  className={`archive-chip leave${p.status === 'rejected' ? ' active' : ''}`}
                  onClick={() => choose([p], false)}
                >
                  Dejarla
                </button>
              </div>
            </div>
          ))}
        </div>
        {rescued.length > shown.length && (
          <button type="button" className="btn btn-secondary" onClick={() => setShowAll(true)}>
            Ver las {rescued.length.toLocaleString()}
          </button>
        )}
      </div>

      {current && (
        <div className="folder-viewer" role="dialog" aria-modal="true" onClick={() => setViewing(null)}>
          <div className="folder-viewer-bar" onClick={(e) => e.stopPropagation()}>
            <span className="folder-viewer-path" title={current.rel_path}>{current.rel_path}</span>
            <span className="archive-muted">
              {METHODS[current.method]?.(current.share)} · archivo dañado: {size(current.size)}
            </span>
            <button type="button" className="archive-chip" onClick={() => choose([current], true)}>Quedármela</button>
            <button type="button" className="archive-chip" onClick={() => choose([current], false)}>Dejarla</button>
            <button type="button" className="archive-chip" onClick={() => setViewing(null)} aria-label="Cerrar"><X size={18} /></button>
          </div>
          <div className="folder-viewer-frame" style={{ gridColumn: '1 / -1' }} onClick={(e) => e.stopPropagation()}>
            <img src={catalogImages.rescued(current.sha256)} alt={current.rel_path} />
          </div>
        </div>
      )}
    </div>
  );
}

export default ArchiveRescue;
