import { Trash2, Star, X } from 'lucide-react';
import './BatchActionBar.css';

// `deleteLabel` / `deleteTitle`: the archive review discards instead of deleting
function BatchActionBar({
  selectedIds, total, onFavorite, onDelete, onClear, isLoading,
  deleteLabel = 'Delete', deleteTitle = 'Delete selected photos'
}) {
  if (selectedIds.length === 0) {
    return null;
  }

  return (
    <div className="batch-action-bar">
      <div className="batch-info">
        <span className="batch-count">
          {selectedIds.length} of {total} selected
        </span>
      </div>

      <div className="batch-actions">
        <button
          className="batch-btn batch-btn-favorite"
          onClick={onFavorite}
          disabled={isLoading}
          title="Add to favorites"
        >
          <Star size={18} />
          <span>Favorite</span>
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
          title="Clear selection"
        >
          <X size={18} />
          <span>Clear</span>
        </button>
      </div>

      {isLoading && (
        <div className="batch-loading">
          <div className="spinner"></div>
          <span>Processing...</span>
        </div>
      )}
    </div>
  );
}

export default BatchActionBar;
