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
      <div className="sheet-heading">
        <div className="portrait-placeholder" aria-hidden="true">
          <span>
            {name
              .trim()
              .split(/\s+/)
              .slice(0, 2)
              .map((part) => part[0]?.toUpperCase())
              .join("")}
          </span>
        </div>
        <div>
          <p className="sheet-kicker">Character dossier</p>
          <h2 className="sheet-title">{name}</h2>
        </div>
      </div>
      <div className="sheet-grid">
        <div className="sheet-field">
          <label>Archetype</label>
          <span className="archetype-value">{archetype}</span>
        </div>
        <div className="sheet-field">
          <label>Location</label>
          <span>{location}</span>
        </div>
        <div className="sheet-field sheet-stat">
          <label>Sanity</label>
          <span>{sanity}</span>
        </div>
        <div className="sheet-field sheet-stat">
          <label>Rift</label>
          <span>{rift}</span>
        </div>
        <div className="sheet-field sheet-stat">
          <label>Dread</label>
          <span>{dread}</span>
        </div>
      </div>
    </div>
  );
}
