import { Brand, Icon, photo } from './design'
import type { DestinationGuide } from './destinations'

export function DestinationDetails({ guide, onPlan }: {
  guide: DestinationGuide
  onPlan: (guide: DestinationGuide) => void
}) {
  return <>
    <header className="guide-header">
      <div className="frame landing-nav">
        <Brand />
        <nav aria-label="Destination navigation"><a href="#explore">All destinations</a></nav>
      </div>
    </header>
    <main className="frame guide" id="main-content" tabIndex={-1}>
      <section className="guide-hero card" aria-labelledby="destination-title">
        <img src={photo(guide.asset)} alt="" fetchPriority="high" />
        <div className="guide-hero-copy">
          <p className="eyebrow">Editorial destination guide · {guide.country}</p>
          <h1 id="destination-title">{guide.name}</h1>
          <p>{guide.description}</p>
          <a className="button light" href="#planner" onClick={() => onPlan(guide)}>Plan a trip to {guide.name}</a>
        </div>
      </section>
      <div className="guide-grid">
        <div className="guide-story">
          <section aria-labelledby="destination-overview">
            <h2 id="destination-overview">Destination overview</h2>
            <p>{guide.overview}</p>
          </section>
          <section aria-labelledby="destination-experiences">
            <h2 id="destination-experiences">Popular experiences</h2>
            <ul className="guide-experiences">
              {guide.experiences.map(experience => <li key={experience}>{experience}</li>)}
            </ul>
          </section>
          <section aria-labelledby="destination-culture">
            <h2 id="destination-culture">Food and culture</h2>
            <p>{guide.culture}</p>
          </section>
        </div>
        <aside className="guide-aside">
          <section className="card card-body guide-season" aria-labelledby="destination-season">
            <Icon name="calendar_month" />
            <h2 id="destination-season">Best time to visit</h2>
            <p><strong>{guide.season}</strong></p>
            <p>{guide.timing}</p>
          </section>
          <figure className="card guide-photo">
            <img src={import.meta.env.BASE_URL + 'detail-' + guide.asset + '.jpg'} alt={guide.related.caption} loading="lazy" />
            <figcaption className="card-body">
              {guide.related.caption}
              <a className="text-link" href={guide.related.url}>Photo credit<span className="sr-only"> for {guide.related.caption}</span></a>
            </figcaption>
          </figure>
        </aside>
      </div>
      <footer className="guide-sources">
        <p className="muted">This editorial guide is for inspiration. It does not show live conditions, availability, or prices.</p>
        <details>
          <summary>Editorial sources</summary>
          <ul>{guide.sources.map(([name, url]) => <li key={url}><a className="text-link" href={url}>{name}</a></li>)}</ul>
        </details>
      </footer>
    </main>
  </>
}
