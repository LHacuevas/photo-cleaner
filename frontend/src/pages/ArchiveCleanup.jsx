import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeft, Copy as CopyIcon, FileX, ImageOff, Star, Trash2 } from 'lucide-react';
import { apiErrorMessage, catalogAPI, catalogImages } from '../services/api';
import { useToast } from '../components/Toast';
import useBackgroundTask from '../hooks/useBackgroundTask';
import { formatFileSize } from '../utils/format';
import './Archive.css';
import './ArchiveTools.css';

const PAGE = 60;

function size(bytes) {
  return formatFileSize(bytes) === 'N/A' ? '0 B' : formatFileSize(bytes);
}

function SampleThumb({ sha }) {
  const [failed, setFailed] = useState(false);
  return failed ? <ImageOff size={20} className="archive-muted" /> : (
    <img src={catalogImages.thumb(sha)} alt="" loading="lazy" onError={() => setFailed(true)} />
  );
}

// What the trash folders of each disk hold, and the button to delete for good what can go
function TrashCards({ trash, loading, emptying, disk, progress, onEmpty }) {
  const disks = Object.entries(trash || {});
  return (
    <section className="tools-section">
      <h2><Trash2 size={18} /> Papelera de cada disco</h2>
      <p className="archive-muted">
        Lo que descartas, los originales sustituidos por una versión más pequeña y las copias idénticas que sobran se mueven a
        {' '}<code>_papelera</code> y <code>_originales_reemplazados</code> en cada disco; nunca se borran en el momento.
        Aquí se borran definitivamente, pero solo lo que es seguro: que en ese disco siga habiendo una copia idéntica, o que
        la decisión ya esté aplicada en todos los discos (y que la versión pequeña que sustituyó a un original esté al menos en
        dos discos). Cualquier otra cosa que haya ahí no se toca. Los archivos dañados apartados (<code>_dañados</code>) nunca
        se borran desde aquí.
      </p>
      {!trash && loading && (
        <div className="archive-loading" role="status"><div className="spinner"></div> Cargando papelera…</div>
      )}
      {!trash && !loading && <p className="dialog-warn-text">No se ha podido leer la papelera. Recarga la página para reintentarlo.</p>}
      {trash && disks.length === 0 && <p className="archive-muted">La papelera de todos los discos está vacía.</p>}
      <div className="tools-cards">
        {disks.map(([name, t]) => (
          <div key={name} className="tools-card">
            <strong>{name}{t.connected ? '' : ' (sin conectar)'}</strong>
            <span>{t.files.toLocaleString()} archivos, {size(t.bytes)}</span>
            <span>Se pueden borrar ya sin perder nada: <strong>{t.can_go.toLocaleString()}</strong> ({size(t.can_go_bytes)})</span>
            {t.waiting > 0 && (
              <div className="archive-muted">
                Todavía no se pueden borrar: {t.waiting.toLocaleString()} ({size(t.waiting_bytes)}). Un archivo puede tener
                varios motivos:
                <ul className="trash-reasons">
                  {Object.entries(t.waiting_on).map(([other, n]) => (
                    <li key={other}>
                      {n.toLocaleString()} porque en «{other}» aún no se han aplicado tus cambios (reducir o descartar).
                      Conecta «{other}» y usa «Sincronizar discos».
                    </li>
                  ))}
                  {t.few_copies > 0 && (
                    <li>
                      {t.few_copies.toLocaleString()} porque su versión pequeña está en un solo disco y tiene que estar en dos.
                      Usa «Sincronizar discos» para copiarla a otro.
                    </li>
                  )}
                </ul>
              </div>
            )}
            {t.unknown > 0 && (
              <span className="archive-muted">
                No se tocan: {t.unknown.toLocaleString()} ({size(t.unknown_bytes)}); el catálogo no sabe por qué están ahí
              </span>
            )}
            <button
              type="button"
              className="btn btn-secondary"
              disabled={!t.connected || !t.can_go || emptying}
              onClick={() => onEmpty(name, t)}
              title={emptying ? `Espera a que termine el borrado de «${disk}»`
                : t.connected ? 'Borrar definitivamente lo que se puede borrar ya' : `Conecta «${name}»`}
            >
              <Trash2 size={16} /> {emptying && name === disk ? `Borrando… ${progress}%` : `Borrar ${t.can_go.toLocaleString()} definitivamente`}
            </button>
          </div>
        ))}
      </div>
    </section>
  );
}

// What the disk no longer has since the last scans: forgotten by folders when it was deleted on purpose
function GoneSection({ volume, gone, onForget }) {
  if (!gone) {
    return null;
  }
  const forgetAll = gone.groups.map((g) => g.path);
  return (
    <section className="tools-section">
      <h2><FileX size={18} /> Desaparecidos de «{volume}»</h2>
      <p className="archive-muted">
        Archivos que el último escaneo de este disco ya no encontró. El catálogo los conserva (⚠ en Catálogo del archivo) para
        que no pase desapercibida una foto perdida por accidente. Si los borraste a propósito, olvídalos aquí: las carpetas
        desaparecen del catálogo. En el disco no se escribe nada. Vuelve a escanear antes el disco (catalog.py escanear) para
        que el catálogo sepa qué borraste.
      </p>
      {gone.groups.length === 0 && <p className="archive-muted">No falta nada: el disco tiene todo lo que dice el catálogo.</p>}
      {gone.groups.length > 1 && (
        <button type="button" className="btn btn-secondary" style={{ alignSelf: 'flex-start' }} onClick={() => onForget(forgetAll, gone)}>
          Olvidar los {gone.files.toLocaleString()} archivos desaparecidos
        </button>
      )}
      {gone.groups.map((g) => (
        <div key={g.path} className="dup-group">
          <div className="dup-folders">
            <strong>{g.path || '/'}</strong>
            <span className="archive-muted">
              {g.whole ? 'ha desaparecido la carpeta entera' : 'han desaparecido algunos de sus propios archivos'} · e.g. {g.sample.slice(0, 3).join(', ')}
            </span>
            {g.lost > 0 && (
              <span className="dialog-warn-text">
                {g.lost.toLocaleString()} fotos o vídeos solo estaban aquí: ya no los tiene ningún disco
              </span>
            )}
          </div>
          <div className="dup-side">
            <span>
              {g.files.toLocaleString()} archivos · {size(g.bytes)}
              {g.media > 0 && ` · ${g.media.toLocaleString()} fotos o vídeos`}
            </span>
            <button type="button" className="btn btn-secondary" onClick={() => onForget([g.path], { groups: [g] })}>
              Olvidar
            </button>
          </div>
        </div>
      ))}
    </section>
  );
}

function DuplicateGroup({ group, choice, onChange, onRemove, busy, connected, done }) {
  const keep = choice.keep;
  return (
    <div className={`dup-group${done ? ' done' : ''}`}>
      <div className="dup-folders">
        {group.folders.length === 1 ? (
          <span>
            <strong>{group.folders[0] || '/'}</strong>: el mismo archivo con dos nombres; se queda el que no lleva «(2)» ni
            «copia»
          </span>
        ) : group.folders.map((folder) => (
          <label key={folder} className={folder === keep ? 'keep' : ''}>
            <input
              type="radio"
              name={`keep:${group.folders.join('|')}`}
              checked={folder === keep}
              disabled={done}
              onChange={() => onChange({ ...choice, keep: folder })}
            />
            <span>
              {folder || '/'} <span className="archive-muted">({group.own[folder]?.toLocaleString()} archivos)</span>
              {folder === keep && ' ← se los queda'}
              {folder === group.keep && folder !== keep && <span className="archive-muted"> (propuesta)</span>}
            </span>
          </label>
        ))}
      </div>
      <div className="dup-side">
        <span>
          {group.files.toLocaleString()} archivos idénticos · <strong>{size(group.bytes)}</strong> por liberar
        </span>
        {group.folders.length > 1 && (
          <label className="archive-check" title="La carpeta que los pierde era una selección de las mejores: se quedan como favoritas">
            <input
              type="checkbox"
              checked={choice.favorites}
              disabled={done}
              onChange={(e) => onChange({ ...choice, favorites: e.target.checked })}
            />
            <Star size={14} /> marcarlas como favoritas
          </label>
        )}
        <button
          type="button"
          className="btn btn-secondary"
          disabled={busy || done || !connected}
          onClick={onRemove}
          title={connected ? 'Las otras copias van a _papelera en este disco' : 'Conecta el disco'}
        >
          {done ? 'Hecho' : group.folders.length > 1 ? 'Dejarlos ahí' : 'Dejar uno'}
        </button>
      </div>
      <div className="dup-sample">
        {group.sample.map((sha) => <SampleThumb key={sha} sha={sha} />)}
      </div>
    </div>
  );
}

// Freeing space: identical copies inside a disk (to its trash), and emptying the trash of each disk
function ArchiveCleanup() {
  const navigate = useNavigate();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();
  const [volumes, setVolumes] = useState([]);
  const volume = searchParams.get('volume') || volumes[0]?.name;
  const [trash, setTrash] = useState(null);
  const [trashLoading, setTrashLoading] = useState(true);   // only the first load: the rest of the page waits for it
  const [duplicates, setDuplicates] = useState(null);
  const [gone, setGone] = useState(null);
  const [choices, setChoices] = useState({});
  const [done, setDone] = useState(new Set());
  const [filter, setFilter] = useState('');
  const [shown, setShown] = useState(PAGE);
  const removeTask = useBackgroundTask();
  const emptyTask = useBackgroundTask();
  const [emptyingDisk, setEmptyingDisk] = useState(null);   // the disk emptyTask is about

  useEffect(() => {
    catalogAPI.volumes().then((response) => setVolumes(response.data)).catch(() => setVolumes([]));
  }, []);
  const connected = !!volumes.find((v) => v.name === volume)?.connected;

  const loadTrash = useCallback(() => {
    catalogAPI.trash().then((response) => setTrash(response.data))
      .catch((error) => toast.error(apiErrorMessage(error, 'No se puede leer la papelera de los discos')))
      .finally(() => setTrashLoading(false));
  }, [toast]);

  const loadDuplicates = useCallback(async () => {
    if (!volume) {
      return;
    }
    setDuplicates(null);
    try {
      const response = await catalogAPI.duplicates(volume);
      setDuplicates(response.data);
      setChoices(Object.fromEntries(response.data.groups.map((g) => [
        g.folders.join('|'), { folders: g.folders, keep: g.keep, favorites: g.favorites }])));
      setDone(new Set());
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se pueden buscar las copias idénticas'));
    }
  }, [volume, toast]);

  const loadGone = useCallback(() => {
    if (volume) {
      catalogAPI.gone(volume).then((response) => setGone(response.data))
        .catch((error) => toast.error(apiErrorMessage(error, 'No se puede leer qué ha desaparecido del disco')));
    }
  }, [volume, toast]);

  // Heavy queries that slow each other down: the trash goes first, alone, and then the other two.
  // The timer drops the repeated first load of StrictMode in development.
  useEffect(() => {
    const timer = setTimeout(loadTrash);
    return () => clearTimeout(timer);
  }, [loadTrash]);
  useEffect(() => {
    setGone(null);
    if (!trashLoading) {
      loadGone();
    }
  }, [loadGone, trashLoading]);
  useEffect(() => {
    setDuplicates(null);
    if (!trashLoading) {
      loadDuplicates();
    }
  }, [loadDuplicates, trashLoading]);

  const removeStatus = removeTask.status;
  const removeResult = removeTask.result;
  useEffect(() => {
    if (removeStatus === 'completed' && removeResult) {
      const r = removeResult;
      const message = `${r.moved.toLocaleString()} copias idénticas movidas a _papelera (${size(r.bytes)})`
        + (r.favorites ? `, ${r.favorites} marcadas como favoritas` : '');
      if (r.error_count) {
        toast.error(`${message}; ${r.error_count} sin mover: ${r.errors[0]?.path}: ${r.errors[0]?.error}`);
      } else {
        toast.success(message);
      }
      loadTrash();
    } else if (removeStatus === 'failed') {
      toast.error(removeTask.error || 'No se han podido mover las copias');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [removeStatus, removeResult]);

  const emptyStatus = emptyTask.status;
  const emptyResult = emptyTask.result;
  useEffect(() => {
    if (emptyStatus === 'completed' && emptyResult) {
      const r = emptyResult;
      const message = `${r.deleted.toLocaleString()} archivos borrados definitivamente (${size(r.bytes)})`
        + (r.kept ? `, ${r.kept.toLocaleString()} conservados` : '');
      if (r.error_count) {
        toast.error(`${message}; ${r.error_count} sin borrar: ${r.errors[0]?.path}: ${r.errors[0]?.error}`);
      } else {
        toast.success(message);
      }
      loadTrash();
    } else if (emptyStatus === 'failed') {
      toast.error(emptyTask.error || 'No se ha podido vaciar la papelera');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [emptyStatus, emptyResult]);

  const groups = useMemo(() => {
    const text = filter.trim().toLowerCase();
    return (duplicates?.groups || []).filter((g) => !text || g.folders.some((f) => f.toLowerCase().includes(text)));
  }, [duplicates, filter]);
  const pending = groups.filter((g) => !done.has(g.folders.join('|')));
  const busy = removeTask.isRunning || emptyTask.isRunning;

  const remove = async (list) => {
    const chosen = list.map((g) => choices[g.folders.join('|')]);
    try {
      const response = await catalogAPI.removeDuplicates(volume, chosen);
      removeTask.setTaskId(response.data.task_id);
      setDone((current) => new Set([...current, ...list.map((g) => g.folders.join('|'))]));
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se pueden mover las copias'));
    }
  };

  const removeAll = () => {
    const bytes = pending.reduce((sum, g) => sum + g.bytes, 0);
    if (window.confirm(
      `¿Dejar los archivos de los ${pending.length.toLocaleString()} grupos ${filter ? 'que se ven ' : ''}donde dice cada uno, y `
      + `mover las otras copias (${size(bytes)}) a _papelera en «${volume}»?\n\n`
      + 'Mira antes las carpetas elegidas: se propone la que no se llama como una copia y tiene '
      + 'más archivos. No se borra nada: la papelera la vacías tú después.',
    )) {
      remove(pending);
    }
  };

  const forget = async (paths, which) => {
    const files = which.groups.reduce((sum, g) => sum + g.files, 0);
    const lost = which.groups.reduce((sum, g) => sum + g.lost, 0);
    if (!window.confirm(
      `¿Olvidar ${files.toLocaleString()} archivos que ya no están en «${volume}»?\n\n`
      + (lost ? `ATENCIÓN: ${lost.toLocaleString()} son fotos o vídeos que ya no tiene ningún disco. Si no los `
        + 'borraste a propósito, búscalos antes (Papelera de reciclaje, otras copias).\n\n' : '')
      + 'Solo cambia el catálogo: en el disco ya no están.',
    )) {
      return;
    }
    try {
      const result = (await catalogAPI.forgetGone(volume, paths)).data;
      toast.success(`${result.files.toLocaleString()} archivos olvidados (${size(result.bytes)})`);
      loadGone();
      loadDuplicates();
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se pueden olvidar'));
    }
  };

  const emptyTrash = (name, t) => {
    if (window.confirm(
      `¿Borrar definitivamente ${t.can_go.toLocaleString()} archivos (${size(t.can_go_bytes)}) de la papelera de «${name}»?\n\n`
      + 'Cada uno tiene una copia idéntica que sigue en ese disco, o tu decisión ya está aplicada en todos los discos. '
      + 'Esto no se puede deshacer.',
    )) {
      catalogAPI.emptyTrash(name)
        .then((response) => {
          setEmptyingDisk(name);
          emptyTask.setTaskId(response.data.task_id);
        })
        .catch((error) => toast.error(apiErrorMessage(error, 'No se puede vaciar la papelera')));
    }
  };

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
          <h1>Liberar espacio</h1>
        </div>
      </div>

      <div className="archive-content">
        <TrashCards trash={trash} loading={trashLoading} emptying={emptyTask.isRunning} disk={emptyingDisk}
          progress={emptyTask.progress} onEmpty={emptyTrash} />

        <div className="archive-controls">
          <span>Disco:</span>
          {volumes.map((v) => (
            <button
              key={v.name}
              type="button"
              className={`archive-chip${v.name === volume ? ' active' : ''}`}
              onClick={() => { setSearchParams({ volume: v.name }); setShown(PAGE); }}
            >
              {v.name}{v.connected ? '' : ' (sin conectar)'}
            </button>
          ))}
        </div>

        <GoneSection volume={volume} gone={gone} onForget={forget} />

        <section className="tools-section">
          <h2><CopyIcon size={18} /> Copias idénticas dentro de un disco</h2>
          <p className="archive-muted">
            El mismo archivo en dos o más sitios de un disco, casi siempre una carpeta entera copiada dos veces. Elige la carpeta
            que se los queda; las otras copias van a <code>_papelera</code> en ese disco. La foto no se descarta y los demás
            discos no cambian.
          </p>
          <div className="archive-toolbar">
            <span />
            <input
              className="input"
              placeholder="Filtrar por carpeta"
              value={filter}
              onChange={(e) => { setFilter(e.target.value); setShown(PAGE); }}
            />
          </div>
          {!duplicates && volume && <div className="gallery-loading"><div className="spinner"></div></div>}
          {duplicates && (
            <div className="archive-toolbar">
              <span>
                {groups.length.toLocaleString()} grupos de carpetas ·{' '}
                {groups.reduce((sum, g) => sum + g.extra, 0).toLocaleString()} copias de más ·{' '}
                <strong>{size(groups.reduce((sum, g) => sum + g.bytes, 0))}</strong> por liberar
                {!connected && <span className="dialog-warn-text"> · conecta «{volume}» para moverlas</span>}
              </span>
              <button
                type="button"
                className="btn btn-primary"
                disabled={!connected || busy || !pending.length}
                onClick={removeAll}
              >
                {removeTask.isRunning ? `Moviendo… ${removeTask.progress}%` : `Hacer los ${pending.length.toLocaleString()} como están elegidos`}
              </button>
            </div>
          )}
          {duplicates && groups.length === 0 && <p className="archive-muted">No hay copias idénticas dentro de este disco.</p>}
          {groups.slice(0, shown).map((group) => {
            const key = group.folders.join('|');
            return (
              <DuplicateGroup
                key={key}
                group={group}
                choice={choices[key]}
                onChange={(choice) => setChoices((current) => ({ ...current, [key]: choice }))}
                onRemove={() => remove([group])}
                busy={busy}
                connected={connected}
                done={done.has(key)}
              />
            );
          })}
          {groups.length > shown && (
            <button type="button" className="btn btn-secondary" onClick={() => setShown(shown + PAGE)}>
              Ver más (quedan {(groups.length - shown).toLocaleString()})
            </button>
          )}
        </section>
      </div>
    </div>
  );
}

export default ArchiveCleanup;
