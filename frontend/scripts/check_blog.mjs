#!/usr/bin/env node
// Checks the blog without a build: the filter, the post list, and that every source a post names is still there.
// Usage: node scripts/check_blog.mjs
import assert from 'node:assert/strict';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { POSTS, TAGS, filterPosts, headOf, tagFrom } from '../src/blog/posts.js';
import { EXCERPTS } from '../src/blog/excerpts.js';

const site = resolve(import.meta.dirname, '..');
const repo = resolve(site, '..');
const slugs = (...args) => filterPosts(POSTS, ...args).map((p) => p.slug);

// The filter.
assert.equal(slugs('', null).length, POSTS.length, 'nothing asked, everything shown');
assert.deepEqual(slugs('KEYRINGS', null), ['two-doors'], 'case does not matter');
assert.deepEqual(slugs('  flush   disk ', null), ['nine-runs'], 'every word must match, in any order');
assert.deepEqual(slugs("host's", null), slugs('host’s', null), 'a typed apostrophe finds a printed one');
assert.ok(slugs("host's", null).length, 'and finds something');
assert.deepEqual(slugs('keyrings', 'cost'), [], 'the topic and the words must both match');
assert.deepEqual(slugs('nowhere-in-the-blog', null), []);
for (const tag of TAGS) assert.ok(slugs('', tag).length && slugs('', tag).length < POSTS.length, `topic ${tag} narrows the list`);

const made = [{ title: 'aa', summary: 'bb', description: 'cc', stands: 'dd', tags: ['ee'] }];
for (const word of ['aa', 'bb', 'cc', 'dd', 'ee']) assert.equal(filterPosts(made, word, null).length, 1, `search looks at every field: ${word}`);

// A post's topics link to the index with ?tag=. The page reads it in an effect, which only a browser runs: this looks for the call.
for (const tag of TAGS) assert.equal(tagFrom(`?tag=${tag}`), tag);
assert.equal(tagFrom('?tag=nope'), null);
assert.equal(tagFrom(''), null);
assert.match(readFileSync(resolve(site, 'src/pages/Blog.jsx'), 'utf8'), /useEffect\(\(\) => setTag\(tagFrom\(window\.location\.search\)\), \[\]\)/, 'the index reads ?tag=');
assert.ok(readFileSync(resolve(site, 'src/components/Post.jsx'), 'utf8').includes('`/blog/?tag=${t}`'), 'a post links its topics');

// The post list: each post has its page, its folder and its card, and a description that fits a search result.
assert.equal(new Set(POSTS.map((p) => p.slug)).size, POSTS.length, 'slugs are unique');
for (const { slug, page } of POSTS) {
  for (const file of [`blog/${slug}/index.html`, `src/pages/blog/${page}.jsx`, `src/entries/blog/${page}.jsx`]) assert.ok(existsSync(resolve(site, file)), `${file} is missing`);
  assert.ok(readFileSync(resolve(site, `blog/${slug}/index.html`), 'utf8').includes(`/src/entries/blog/${page}.jsx`), `${slug} starts its own page`);
}
for (const folder of ['blog', ...POSTS.map((p) => `blog/${p.slug}`)]) {
  const head = headOf(folder);
  assert.ok(head.description.length <= 160, `${folder}: the description has ${head.description.length} characters`);
  assert.ok(!/[<>"&]/.test(head.title + head.description), `${folder}: goes into an HTML attribute as it is`);
}
assert.equal(headOf('decisions'), null);

// The sources: every file a receipt or an excerpt names exists, and every quoted line is still in it, in order.
for (const name of readdirSync(resolve(site, 'src/pages/blog'))) {
  for (const [, file] of readFileSync(resolve(site, 'src/pages/blog', name), 'utf8').matchAll(/file="([^"]+)"/g)) assert.ok(existsSync(resolve(repo, file)), `${name} names ${file}, which does not exist`);
}
for (const [id, { file, code, mark = [] }] of Object.entries(EXCERPTS)) {
  const lines = readFileSync(resolve(repo, file), 'utf8').split('\n');
  let at = 0;
  let cut = true; // whether the next line may be further down
  for (const line of code.split('\n')) {
    if (line === '…') { cut = true; continue; }
    const found = lines.indexOf(line, at);
    assert.ok(found >= 0 && (cut || found === at), `excerpt ${id}: not in ${file} here: ${line.trim()}`);
    at = found + 1;
    cut = false;
  }
  for (const part of mark) assert.ok(code.includes(part), `excerpt ${id}: nothing to mark: ${part}`);
}
console.log(`blog: ${POSTS.length} posts, ${TAGS.length} topics and ${Object.keys(EXCERPTS).length} excerpts check out`);
