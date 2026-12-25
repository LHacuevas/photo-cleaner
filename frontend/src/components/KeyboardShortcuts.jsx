import { useState, useEffect } from 'react';
import { X } from 'lucide-react';
import './KeyboardShortcuts.css';

function KeyboardShortcuts() {
  const [isOpen, setIsOpen] = useState(false);

  useEffect(() => {
    const handleKeyPress = (e) => {
      // Open on '?' ('h' is the gallery's flip shortcut)
      if (e.key === '?' && !isOpen) {
        e.preventDefault();
        setIsOpen(true);
      }
      // Close on Escape
      if (e.key === 'Escape' && isOpen) {
        setIsOpen(false);
      }
    };

    window.addEventListener('keydown', handleKeyPress);
    return () => window.removeEventListener('keydown', handleKeyPress);
  }, [isOpen]);

  if (!isOpen) return null;

  return (
    <div className="keyboard-shortcuts-overlay" onClick={() => setIsOpen(false)}>
      <div className="keyboard-shortcuts-modal" onClick={(e) => e.stopPropagation()}>
        <div className="shortcuts-header">
          <h2>⌨️ Atajos de teclado</h2>
          <button className="close-btn" onClick={() => setIsOpen(false)}>
            <X size={24} />
          </button>
        </div>

        <div className="shortcuts-content">
          <div className="shortcuts-section">
            <h3>Galería</h3>
            <div className="shortcuts-list">
              <div className="shortcut-item">
                <kbd>←</kbd>
                <span>Foto anterior</span>
              </div>
              <div className="shortcut-item">
                <kbd>→</kbd>
                <span>Foto siguiente</span>
              </div>
              <div className="shortcut-item">
                <kbd>Re Pág</kbd>
                <span>Retroceder una página de miniaturas</span>
              </div>
              <div className="shortcut-item">
                <kbd>Av Pág</kbd>
                <span>Avanzar una página de miniaturas</span>
              </div>
              <div className="shortcut-item">
                <kbd>Inicio</kbd>
                <span>Primera foto (Fin: la última)</span>
              </div>
              <div className="shortcut-item">
                <kbd>F</kbd>
                <span>Marcar o desmarcar favorita (también *)</span>
              </div>
              <div className="shortcut-item">
                <kbd>D</kbd>
                <span>Borrar la foto (también Supr)</span>
              </div>
              <div className="shortcut-item">
                <kbd>R</kbd>
                <span>Girar 90° a la derecha</span>
              </div>
              <div className="shortcut-item">
                <kbd>H</kbd>
                <span>Voltear en horizontal</span>
              </div>
              <div className="shortcut-item">
                <kbd>V</kbd>
                <span>Cambiar entre original y versión web</span>
              </div>
              <div className="shortcut-item">
                <kbd>M</kbd>
                <span>Ver la foto en el mapa</span>
              </div>
              <div className="shortcut-item">
                <kbd>L</kbd>
                <span>Lupa: ampliar el punto bajo el cursor</span>
              </div>
              <div className="shortcut-item">
                <kbd>+ / −</kbd>
                <span>Aumento de la lupa (o rueda del ratón)</span>
              </div>
              <div className="shortcut-item">
                <kbd>Ctrl+clic</kbd>
                <span>Seleccionar miniaturas para acciones por lotes</span>
              </div>
            </div>
          </div>

          <div className="shortcuts-section">
            <h3>Duplicados</h3>
            <div className="shortcuts-list">
              <div className="shortcut-item">
                <kbd>1-9</kbd>
                <span>Elegir la foto que se queda</span>
              </div>
              <div className="shortcut-item">
                <kbd>0</kbd>
                <span>Conservar las seleccionadas y borrar las demás</span>
              </div>
              <div className="shortcut-item">
                <kbd>Supr</kbd>
                <span>Borrar las seleccionadas</span>
              </div>
              <div className="shortcut-item">
                <kbd>Z</kbd>
                <span>Deshacer el último borrado (unos segundos)</span>
              </div>
              <div className="shortcut-item">
                <kbd>Esc</kbd>
                <span>Quitar la selección</span>
              </div>
              <div className="shortcut-item">
                <kbd>L</kbd>
                <span>Lupa: ampliar el mismo punto de todas las fotos</span>
              </div>
              <div className="shortcut-item">
                <kbd>+ / −</kbd>
                <span>Aumento de la lupa (o rueda del ratón)</span>
              </div>
              <div className="shortcut-item">
                <kbd>S</kbd>
                <span>Saltar al grupo siguiente</span>
              </div>
              <div className="shortcut-item">
                <kbd>←</kbd>
                <span>Grupo anterior</span>
              </div>
              <div className="shortcut-item">
                <kbd>→</kbd>
                <span>Grupo siguiente</span>
              </div>
            </div>
          </div>

          <div className="shortcuts-section">
            <h3>General</h3>
            <div className="shortcuts-list">
              <div className="shortcut-item">
                <kbd>?</kbd>
                <span>Mostrar esta ayuda</span>
              </div>
              <div className="shortcut-item">
                <kbd>Esc</kbd>
                <span>Cerrar la ayuda</span>
              </div>
            </div>
          </div>
        </div>

        <div className="shortcuts-footer">
          <p>Pulsa <kbd>?</kbd> en cualquier momento para ver esta ayuda</p>
        </div>
      </div>
    </div>
  );
}

export default KeyboardShortcuts;
