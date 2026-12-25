import { FolderOpen } from 'lucide-react';
import { apiErrorMessage, catalogAPI } from '../services/api';
import { useToast } from './Toast';

// Opens a folder (or shows a file) of a catalogued disk in Windows Explorer, if that disk is connected
function OpenInExplorer({ volume, path, connected, label = null, className = 'archive-chip' }) {
  const toast = useToast();
  const where = path ? `«${path}»` : 'el disco';
  const title = connected
    ? `Abrir ${where} de ${volume} en el Explorador de Windows`
    : `Conecta ${volume} para abrir ${where} en el Explorador de Windows`;

  const open = async (e) => {
    e.stopPropagation();
    try {
      await catalogAPI.open(volume, path);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se puede abrir la carpeta'));
    }
  };

  return (
    <button type="button" className={className} onClick={open} disabled={!connected} title={title} aria-label={title}>
      <FolderOpen size={14} />
      {label}
    </button>
  );
}

export default OpenInExplorer;
