import { Trash2, Star, X } from 'lucide-react';
import './BatchActionBar.css';

// `deleteLabel` / `deleteTitle`: the archive review discards instead of deleting
function BatchActionBar({
  selectedIds, total, onFavorite, onDelete, onClear, isLoading,
  deleteLabel = 'Borrar', deleteTitle = 'Borrar las fotos seleccionadas'
}) {
  if (selectedIds.length === 0) {
    return null;
  }

  return (
    <div className="batch-action-bar">
      <div className="batch-info">
        <span className="batch-count">
          {selectedIds.length} de {total} seleccionadas
        </span>
      </div>

      <div className="batch-actions">
        <button
          className="batch-btn batch-btn-favorite"
          onClick={onFavorite}
          disabled={isLoading}
          title="Añadir a favoritas"
        >
          <Star size={18} />
          <span>Favorita</span>
        </button>

        <button
          className="batch-btn batch-btn-delete"
          onClick={onDelete}
          disabled={isLoading}
          title={deleteTitle}
        >
          <Trash2 size={18} />
          <span>{deleteLabel}</span>
        </button>

        <button
          className="batch-btn batch-btn-clear"
          onClick={onClear}
          disabled={isLoading}
          title="Quitar la selección"
        >
          <X size={18} />
          <span>Quitar selección</span>
        </button>
      </div>

      {isLoading && (
        <div className="batch-loading">
          <div className="spinner"></div>
          <span>Procesando…</span>
        </div>
      )}
    </div>
  );
}

export default BatchActionBar;
