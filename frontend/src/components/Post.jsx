import { Children, useMemo } from 'react';
import Shell from './Shell.jsx';
import { Icon } from './Status.jsx';
import { POSTS } from '../blog/posts.js';
import { shortDate } from '../lib/words.js';
import { EXCERPTS } from '../blog/excerpts.js';
import site from '../../site.config.js';
import './Post.css';

const source = (file) => `${site.repoUrl}/blob/main/${file}`;
const idOf = (title) => title.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');

// What kind of evidence a claim has. A test and a run show it working; code and the log only say it.
const KINDS = {
  cloud: ['Seen on Cloud Run', 'built'], test: ['Tested', 'built'], run: ['In the run record', 'built'],
  code: ['In the code'], log: ['Decision log'], unpublished: ['Not published yet'],
};

/** One receipt: the kind of evidence, what it shows, and the file. A path must exist: scripts/check_blog.mjs looks. */
export function Receipt({ kind, file, children }) {
  const [word, icon] = KINDS[kind];
  return (
    <div className={`receipt receipt-${kind}`} role="note" aria-label="Source">
      <p className="receipt-kind">{icon ? <Icon kind={icon} /> : null}{word}</p>
      {children ? <p>{children}</p> : null}
      {file ? <a href={source(file)}><code>{file.split('/').at(-1)}</code></a> : null}
    </div>
  );
}

/** Text with its receipts beside it: in the margin on a wide screen, below it on a phone. */
export function Claim({ by, children }) {
  return <div className="claim"><div className="claim-text">{children}</div><div className="claim-by">{by}</div></div>;
}

export function Section({ title, children }) {
  return <section id={idOf(title)}><h2>{title}</h2>{children}</section>;
}

export function Code({ of }) {
  const { file, code, mark = [] } = EXCERPTS[of];
  return (
    <figure className="code on-petrol on-deep">
      <figcaption><a href={source(file)}><code>{file}</code></a></figcaption>
      <pre tabIndex={0} aria-label={`Excerpt from ${file}`}><code>{code.split('\n').map((line, i) => (
        <span key={i} className={mark.some((m) => line.includes(m)) ? 'is-marked' : line === '…' ? 'is-cut' : undefined}>{line}{'\n'}</span>
      ))}</code></pre>
    </figure>
  );
}

export function Figure({ caption, children }) {
  return <figure className="fig">{children}<figcaption>{caption}</figcaption></figure>;
}

export function Limits({ children }) {
  return <ul className="limits">{Children.map(children, (c) => <li><Icon kind="limit" /><div>{c}</div></li>)}</ul>;
}

/** `built`, `seen` and `open` say what is true today, before the story starts. */
export default function Post({ slug, lead, built, seen, open, children }) {
  const at = POSTS.findIndex((p) => p.slug === slug);
  const post = POSTS[at];
  const others = [POSTS[(at + 1) % POSTS.length], POSTS[(at + 2) % POSTS.length]];
  const titles = useMemo(() => Children.toArray(children).filter((c) => c.type === Section).map((c) => c.props.title), [children]);
  return (
    <Shell active="blog">
      <article className="bl on-paper">
        <header className="wrap post-top">
          <a className="post-up" href="/blog/"><span aria-hidden="true">←</span> Engineering blog</a>
          <h1>{post.title}</h1>
          <p className="post-lead">{lead}</p>
          <dl className="stands">
            <div><dt><Icon kind="built" />Built</dt><dd>{built}</dd></div>
            <div><dt><Icon kind="built" />Seen working</dt><dd>{seen}</dd></div>
            <div className="stands-open"><dt><Icon kind="planned" />Not yet</dt><dd>{open}</dd></div>
          </dl>
        </header>
        <div className="wrap post-grid">
          <nav className="post-toc" aria-label="In this post">
            <ol>{titles.map((t) => <li key={t}><a href={`#${idOf(t)}`}>{t}</a></li>)}</ol>
            <p><time dateTime={post.date}>{shortDate(post.date)} {post.date.slice(0, 4)}</time></p>
            <p className="post-tags">{post.tags.map((t) => <a key={t} href={`/blog/?tag=${t}`}>{t}</a>)}</p>
          </nav>
          <div className="post-body">{children}</div>
        </div>
        <footer className="wrap post-next">
          <h2>Read next</h2>
          <ul>{others.map((p) => <li key={p.slug}><a href={`/blog/${p.slug}/`}>{p.title}</a><p>{p.stands}</p></li>)}</ul>
        </footer>
      </article>
    </Shell>
  );
}
