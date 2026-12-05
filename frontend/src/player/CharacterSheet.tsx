import "react";

interface CharacterSheetProps {
  name: string;
  archetype: string;
  location: string;
  sanity: number;
  rift: number;
  dread: number;
}

export function CharacterSheet({
  name,
  archetype,
  location,
  sanity,
  rift,
  dread,
}: CharacterSheetProps) {
  return (
    <div className="character-sheet">
      <h2 className="sheet-title">{name}</h2>
      <div className="sheet-grid">
        <div className="sheet-field">
          <label>Archetype</label>
          <span className="archetype-value">{archetype}</span>
        </div>
        <div className="sheet-field">
          <label>Location</label>
          <span>{location}</span>
        </div>
        <div className="sheet-field">
          <label>Sanity</label>
          <span style={{ color: sanity > 50 ? "#2ecc71" : "#e74c3c" }}>
            {sanity}
          </span>
        </div>
        <div className="sheet-field">
          <label>Rift</label>
          <span style={{ color: rift > 50 ? "#e74c3c" : "#f39c12" }}>{rift}</span>
        </div>
        <div className="sheet-field">
          <label>Dread</label>
          <span style={{ color: dread > 50 ? "#8e44ad" : "#3498db" }}>{dread}</span>
        </div>
      </div>
    </div>
  );
}
