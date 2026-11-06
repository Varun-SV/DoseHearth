---
template: home.html
---

<div class="dh-home">

<div class="dh-flow" id="dh-flow">

<nav class="dh-flow-nav" aria-label="Story progress">
  <ol>
    <li><a href="#station-1" aria-label="Your household server"><span></span></a></li>
    <li><a href="#station-2" aria-label="Phones get reminders, even offline"><span></span></a></li>
    <li><a href="#station-3" aria-label="Reviewed prescriptions and inventory"><span></span></a></li>
    <li><a href="#station-4" aria-label="Get started"><span></span></a></li>
  </ol>
</nav>

<section class="dh-station" id="station-1" aria-labelledby="dh-hero-title">
  <div class="dh-card dh-card--hero">
    <span class="dh-step"><b>1</b> Your household server</span>
    <span class="dh-eyebrow">Private care coordination, kept close to home</span>
    <h1 id="dh-hero-title">Medication care for everyone <em>under your roof.</em></h1>
    <p class="dh-hero__lead">DoseHearth is being built as one calm, household-controlled place for prescriptions, reminders, medicine stock, records, and the people who help care happen.</p>
    <div class="dh-hero__actions">
      <a class="dh-button dh-button--primary" href="downloads/">Download DoseHearth</a>
      <a class="dh-button dh-button--quiet" href="getting-started/">See the project status</a>
    </div>
    <ul class="dh-proof-list" aria-label="Product principles">
      <li>Self-hosted</li>
      <li>Offline-ready</li>
      <li>Local-only AI</li>
    </ul>
    <span class="dh-pill">Pre-alpha &middot; not medical advice</span>
    <p class="dh-scroll-cue" aria-hidden="true">Scroll to follow the flow &darr;</p>
  </div>
</section>

<section class="dh-station dh-station--right" id="station-2" aria-labelledby="station-2-title">
  <div class="dh-card">
    <span class="dh-step"><b>2</b> Phones get reminders</span>
    <h2 id="station-2-title">Reminders that work <em>even offline.</em></h2>
    <p>Keep reminders and dose logging on the device, then synchronize safely when the household server becomes reachable again.</p>
    <p>If a reminder goes unanswered, DoseHearth re-alerts the member, preserves permitted actions, and notifies an authorized manager after the configured grace period.</p>
  </div>
</section>

<section class="dh-station" id="station-3" aria-labelledby="station-3-title">
  <div class="dh-card">
    <span class="dh-step"><b>3</b> Reviewed prescriptions &amp; inventory</span>
    <h2 id="station-3-title">A human reviews every prescription.</h2>
    <p>Scan a photo or PDF locally. DoseHearth keeps uncertain fields visible and creates a reviewable draft&mdash;never an automatic regimen.</p>
    <p>Connect confirmed doses to flexible stock units so the household can see projected run-out and expiry before they become surprises.</p>
    <div class="dh-stock-note" aria-label="Example stock forecast">
      <span>Stock forecast</span>
      <strong>6 days remaining</strong>
      <small>12 tablets &middot; 2 per day</small>
    </div>
  </div>
</section>

<section class="dh-station dh-station--right" id="station-4" aria-labelledby="station-4-title">
  <div class="dh-card">
    <span class="dh-step"><b>4</b> Get started</span>
    <h2 id="station-4-title">Bring it home.</h2>
    <p>The complete vision is documented, but many release gates remain. Download the latest pre-alpha build, or read how to set up your own household server.</p>
    <div class="dh-hero__actions">
      <a class="dh-button dh-button--primary" href="downloads/">Downloads</a>
      <a class="dh-button dh-button--quiet" href="getting-started/">Getting started</a>
      <a class="dh-button dh-button--quiet" href="installation/">Installation</a>
    </div>
    <ul class="dh-link-list" aria-label="More to read">
      <li><a href="operations/">Operate your server <span aria-hidden="true">&rarr;</span></a></li>
      <li><a href="architecture/">Explore the architecture <span aria-hidden="true">&rarr;</span></a></li>
    </ul>
    <p class="dh-notice"><strong>Pre-alpha software, not medical advice.</strong> DoseHearth is not ready for production health data or real medication decisions.</p>
  </div>
</section>

</div>

<div class="dh-home-rest">

<aside class="dh-status-note" aria-label="Project status">
  <span class="dh-status-note__badge">Pre-alpha</span>
  <div>
    <strong>A careful foundation, not a finished medical product.</strong>
    <p>DoseHearth is not ready for production health data or real medication decisions. Every extracted instruction remains a draft until a person confirms it.</p>
  </div>
</aside>

<section class="dh-section" id="care-circle" aria-labelledby="care-circle-title">
  <div class="dh-section__intro">
    <span class="dh-kicker">One household, many kinds of care</span>
    <h2 id="care-circle-title">Designed around people—not database rows.</h2>
    <p>Real homes include independent adults, children, dependants, pets, and trusted helpers. DoseHearth gives each of them a place without flattening their different needs.</p>
  </div>
  <div class="dh-persona-grid">
    <article class="dh-persona-card">
      <span class="dh-persona-card__mark" aria-hidden="true">You</span>
      <h3>Your own routine</h3>
      <p>Keep reminders and logging available through travel, time-zone changes, and offline days.</p>
    </article>
    <article class="dh-persona-card">
      <span class="dh-persona-card__mark" aria-hidden="true">Home</span>
      <h3>People you care for</h3>
      <p>Coordinate children, dependant adults, and independent family members from one household view.</p>
    </article>
    <article class="dh-persona-card">
      <span class="dh-persona-card__mark" aria-hidden="true">Paw</span>
      <h3>Pets count too</h3>
      <p>Give animal companions their own medicines, schedules, records, stock, and caregiver access.</p>
    </article>
    <article class="dh-persona-card">
      <span class="dh-persona-card__mark" aria-hidden="true">Care</span>
      <h3>Trusted helpers</h3>
      <p>Invite a caregiver for selected profiles and actions, then let that access expire automatically.</p>
    </article>
  </div>
</section>

<section class="dh-section dh-section--story" aria-labelledby="real-life-title">
  <div class="dh-section__intro">
    <span class="dh-kicker">Built for real household moments</span>
    <h2 id="real-life-title">Because medication care rarely follows a tidy demo.</h2>
  </div>
  <div class="dh-story-grid">
    <article class="dh-story">
      <span class="dh-story__number">01</span>
      <div>
        <h3>A prescription arrives</h3>
        <p>Scan a photo or PDF locally. DoseHearth keeps uncertain fields visible and creates a reviewable draft—never an automatic regimen.</p>
      </div>
    </article>
    <article class="dh-story">
      <span class="dh-story__number">02</span>
      <div>
        <h3>The medicine cabinet gets low</h3>
        <p>Connect confirmed doses to flexible stock units so the household can see projected run-out and expiry before they become surprises.</p>
      </div>
    </article>
    <article class="dh-story">
      <span class="dh-story__number">03</span>
      <div>
        <h3>A reminder goes unanswered</h3>
        <p>Re-alert the member, preserve permitted actions, and notify an authorized manager after the configured grace period.</p>
      </div>
    </article>
    <article class="dh-story">
      <span class="dh-story__number">04</span>
      <div>
        <h3>The phone loses connection</h3>
        <p>Keep reminders and dose logging on the device, then synchronize safely when the household server becomes reachable again.</p>
      </div>
    </article>
  </div>
</section>

<section class="dh-section" aria-labelledby="journey-title">
  <div class="dh-section__intro dh-section__intro--centered">
    <span class="dh-kicker">From paper to a calmer routine</span>
    <h2 id="journey-title">A human stays in charge at every step.</h2>
  </div>
  <ol class="dh-journey">
    <li>
      <span>1</span>
      <strong>Capture</strong>
      <p>Bring in prescriptions, labels, discharge instructions, or records.</p>
    </li>
    <li>
      <span>2</span>
      <strong>Confirm</strong>
      <p>Review source-linked fields and correct anything uncertain.</p>
    </li>
    <li>
      <span>3</span>
      <strong>Coordinate</strong>
      <p>Activate approved schedules, reminders, permissions, and escalation.</p>
    </li>
    <li>
      <span>4</span>
      <strong>Stay prepared</strong>
      <p>Track confirmed doses, remaining stock, expiry, and household history.</p>
    </li>
  </ol>
</section>

<section class="dh-privacy" aria-labelledby="privacy-title">
  <div class="dh-privacy__mark" aria-hidden="true">
    <img src="assets/images/dosehearth-mark.svg" alt="" width="96" height="96">
  </div>
  <div class="dh-privacy__copy">
    <span class="dh-kicker">Private by architecture</span>
    <h2 id="privacy-title">Your family’s records should not become somebody else’s dataset.</h2>
    <p>Documents, extracted text, medicine names, schedules, and local AI inputs stay on household-controlled phones and servers. External integrations are optional and scoped.</p>
    <div class="dh-inline-links">
      <a href="architecture/">Explore the architecture <span aria-hidden="true">→</span></a>
      <a href="safety-model/">Read the safety model <span aria-hidden="true">→</span></a>
    </div>
  </div>
</section>

<section class="dh-section dh-section--start" aria-labelledby="start-title">
  <div>
    <span class="dh-kicker">Follow the build</span>
    <h2 id="start-title">DoseHearth is still becoming DoseHearth.</h2>
    <p>The complete vision is documented, but many release gates remain. Start with the current status, then explore the product and engineering decisions behind it.</p>
  </div>
  <div class="dh-start-links">
    <a class="dh-button dh-button--primary" href="getting-started/">Start here</a>
    <a class="dh-button dh-button--quiet" href="product-requirements/">Read the requirements</a>
  </div>
</section>

</div>

</div>
