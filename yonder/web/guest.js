// Enhance the initial HTML without starting a member session.
import {$} from './ui.js';
import {articleBody, copyLink} from './reader.js';

// A history restore can skip HTTP even with no-store. Hide the snapshot before freezing it.
window.addEventListener('pagehide', () => {
  document.body.hidden = true;
  document.title = 'Yonder';
});
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });

const search = $('searchBooks');
if (search) {
  search.onsubmit = event => {
    event.preventDefault();
    location.assign('/library?' + new URLSearchParams({q: search.querySelector('input').value.trim()}));
  };
  search.hidden = false;
}
const original = $('original');
if (original) {
  $('shareLink').append(copyLink(location.pathname));
  original.replaceWith(articleBody(original.textContent));
}
