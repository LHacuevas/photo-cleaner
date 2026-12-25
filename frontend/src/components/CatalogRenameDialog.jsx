import { useState } from 'react';
import { AlertTriangle, CheckCircle2, X } from 'lucide-react';
import { apiErrorMessage, catalogAPI } from '../services/api';
import './CatalogDialogs.css';

// The same folder should have the same name on every disk: choose which name stays
function CatalogRenameDialog({ a, b, path, name, partner, volumes, onClose, onDone }) {
  const partnerName = partner.split('/').pop();
  const connected = Object.fromEntries(volumes.map((v) => [v.name, v.connected]));
  const options = [
    { key: 'b', volume: b, path: partner, from: partnerName, to: name },
    { key: 'a', volume: a, path, from: name, to: partnerName },
  ];
  const [choice, setChoice] = useState(connected[b] ? 'b' : 'a');
  const [newName, setNewName] = useState(choice === 'b' ? name : partnerName);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const option = options.find((o) => o.key === choice);

  const choose = (key) => {
    setChoice(key);
    setNewName(options.find((o) => o.key === key).to);
    setError(null);
  };

  const rename = async () => {
    setBusy(true);
    setError(null);
    try {
      await catalogAPI.rename(option.volume, option.path, newName);
      onDone();
      onClose();
    } catch (err) {
      setError(apiErrorMessage(err, 'No se puede cambiar el nombre de la carpeta'));
      setBusy(false);
    }
  };

  return (
    <div className="dialog-backdrop" onClick={busy ? undefined : onClose} role="dialog" aria-modal="true">
      <div className="dialog dialog-small" onClick={(e) => e.stopPropagation()}>
        <div className="dialog-head">
          <h3>La misma carpeta con nombres distintos</h3>
          <button type="button" className="archive-chip" onClick={onClose} aria-label="Cerrar"><X size={16} /></button>
        </div>
        <div className="dialog-body">
          <p className="archive-muted">
            Solo cambia el nombre: la carpeta se queda donde está y el catálogo sigue a sus archivos sin volver a
            leerlos. El disco tiene que estar conectado.
          </p>
          {options.map((o) => (
            <label key={o.key} className="dialog-option">
              <input type="radio" name="rename" checked={choice === o.key} onChange={() => choose(o.key)} />
              <span>
                En <strong>{o.volume}</strong>: «{o.from}» → «{o.to}»
                <div className="archive-muted">{o.path}</div>
                {connected[o.volume]
                  ? <span className="dialog-ok"><CheckCircle2 size={14} /> conectado</span>
                  : <span className="dialog-warn"><AlertTriangle size={14} /> sin conectar</span>}
              </span>
            </label>
          ))}
          <label className="dialog-field">
            <span className="archive-muted">Nombre nuevo</span>
            <input className="input" value={newName} onChange={(e) => setNewName(e.target.value)} />
          </label>
          {error && <p className="dialog-warn-text">{error}</p>}
        </div>
        <div className="dialog-foot">
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || !connected[option.volume] || !newName.trim() || newName.trim() === option.from}
            onClick={rename}
          >
            Renombrar en {option.volume}
          </button>
        </div>
      </div>
    </div>
  );
}

export default CatalogRenameDialog;
