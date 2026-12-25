import { useCallback, useEffect, useRef, useState } from 'react';
import { ImagePlus, Loader } from 'lucide-react';
import { apiErrorMessage, foldersAPI } from '../services/api';
import { useToast } from './Toast';

// Photos copied into a project's folder after its last scan, with a button to add them. Counted when
// shown and when the user comes back to this window (from copying them, for instance).
// `onUpdated` gets the answer of the scan.
function NewPhotosNotice({ folderId, className, onUpdated }) {
  const toast = useToast();
  const [count, setCount] = useState(0);
  const [updating, setUpdating] = useState(false);
  const requestRef = useRef(0);

  const look = useCallback(async () => {
    const request = ++requestRef.current;
    try {
      const response = await foldersAPI.newPhotos(folderId);
      if (request === requestRef.current) {
        setCount(response.data.new_photos);
      }
    } catch (error) {
      console.error('Error al buscar fotos nuevas:', error);   // the notice is only a help
    }
  }, [folderId]);

  useEffect(() => {
    setCount(0);
    look();
    window.addEventListener('focus', look);
    return () => {
      requestRef.current += 1;   // an answer on its way is for another folder
      window.removeEventListener('focus', look);
    };
  }, [look]);

  const handleUpdate = async (event) => {
    event.stopPropagation();   // the whole card opens the project
    try {
      setUpdating(true);
      const { data } = await foldersAPI.rescan(folderId);
      requestRef.current += 1;   // a count asked for before the scan is old
      setCount(0);
      const removed = data.removed_photos
        ? `\nYa no están en el disco (quitadas): ${data.removed_photos.toLocaleString()}`
        : '';
      toast.success(`${data.name}: ${data.new_photos.toLocaleString()} `
        + `${data.new_photos === 1 ? 'foto añadida' : 'fotos añadidas'}${removed}`);
      onUpdated(data);
    } catch (error) {
      toast.error(apiErrorMessage(error, 'No se ha podido actualizar el proyecto'));
    } finally {
      setUpdating(false);
    }
  };

  if (count === 0) {
    return null;
  }
  return (
    <div className={className}>
      <ImagePlus size={16} />
      <span>{count.toLocaleString()} {count === 1 ? 'foto nueva' : 'fotos nuevas'} sin escanear</span>
      <button
        type="button"
        className="btn btn-secondary"
        onClick={handleUpdate}
        disabled={updating}
        title="Añadirlas al proyecto. Si las estás copiando, espera a que termine la copia"
      >
        {updating && <Loader className="animate-spin" size={16} />}
        {updating ? 'Actualizando…' : 'Actualizar'}
      </button>
    </div>
  );
}

export default NewPhotosNotice;
