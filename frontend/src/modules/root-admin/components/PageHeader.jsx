export default function PageHeader({ title, description, actions }) {
  return (
    <div className="ra-page-header">
      <div>
        <h1>{title}</h1>
        {description ? <p>{description}</p> : null}
      </div>
      {actions ? <div className="ra-page-actions">{actions}</div> : null}
    </div>
  );
}
