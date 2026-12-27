import { useEffect, useState } from 'react';
import Shell from '../components/Shell.jsx';
import Plate from '../components/BlogPlates.jsx';
import { POSTS, TAGS, filterPosts } from '../blog/posts.js';
import { shortDate } from '../lib/words.js';
import '../components/Post.css';
import './Blog.css';

export default function Blog() {
  const [query, setQuery] = useState('');
  const [tag, setTag] = useState(null);
  // A post's tag links here with ?tag=. Read after the first render, which has to match the prerendered page.
  useEffect(() => {
    const asked = new URLSearchParams(window.location.search).get('tag');
    if (TAGS.includes(asked)) setTag(asked);
  }, []);
  const shown = filterPosts(POSTS, query, tag);
  return (
    <Shell active="blog">
      <div className="bl on-paper">
        <header className="wrap bx-top">
          <h1>Engineering blog</h1>
          <div className="bx-intro">
            <p className="post-lead">How Agent Lab runs agents it does not trust: what we built, what got past it, and what is still open.</p>
            <p>Claims carry a receipt in the margin: the test, the run, the code or the decision they come from. For the whole system in six steps, read <a href="/how-it-works/">How it works</a>.</p>
          </div>
        </header>
        <search className="wrap bx-find">
          <label className="bx-search"><span>Search posts</span><input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="flush, keyring, fence" autoComplete="off" /></label>
          <div className="bx-tags" role="group" aria-label="Filter by topic">
            {[null, ...TAGS].map((t) => <button key={t ?? 'all'} type="button" aria-pressed={tag === t} onClick={() => setTag(t)}>{t ?? 'all'}</button>)}
          </div>
          <p className="bx-count" role="status">{shown.length} of {POSTS.length} posts</p>
        </search>
        <ul className="wrap bx-list">
          {shown.map((p) => (
            <li key={p.slug}>
              <Plate of={p.slug} />
              <div>
                <h2><a href={`/blog/${p.slug}/`}>{p.title}</a></h2>
                <p className="bx-sum">{p.summary}</p>
                <p className="bx-stands">{p.stands}</p>
                <p className="bx-meta"><time dateTime={p.date}>{shortDate(p.date)} {p.date.slice(0, 4)}</time>{p.tags.map((t) => <span key={t}>{t}</span>)}</p>
              </div>
            </li>
          ))}
        </ul>
        {shown.length ? null : (
          <div className="wrap bx-none">
            <p className="post-lead">No post matches.</p>
            <button type="button" className="btn" onClick={() => { setQuery(''); setTag(null); }}>Show all posts</button>
          </div>
        )}
      </div>
    </Shell>
  );
}
