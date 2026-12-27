// The blog's posts, in the order the index shows them. Plain data: the build, the index, the social cards and the check
// all read it, so a title or a description is written once.
//   description: for search results and link previews, 160 characters at most
//   stands: what is true today, in one line for the index
export const POSTS = [
  {
    slug: 'graded-apart',
    page: 'GradedApart',
    date: '2026-12-26',
    title: 'A patch could read its own answer key',
    summary: 'The hidden check ran in the same sandbox as the code it graded. A test patch that went looking for the answers got 4 of 4. Two sandboxes inside a third took that away.',
    description: 'How a patch could read the hidden check that graded it, and how two sandboxes inside a third keep the two apart.',
    stands: 'Built for tasks that start a service. No paid run has used it yet.',
    tags: ['sandbox', 'grading'],
  },
  {
    slug: 'nine-runs',
    page: 'NineRuns',
    date: '2026-12-26',
    title: 'What nine runs of one task broke',
    summary: 'Seven local runs and two on Cloud Run, all on the same small chat service. One patch held only cache files. One dropped the flush to disk to go faster. Most left a test or a changed setting behind.',
    description: 'Nine recorded agent runs on one example task: what failed, what passed for the wrong reason, and what changed after each.',
    stands: 'Fixes built and tested. One task and nine runs say nothing about a success rate.',
    tags: ['agents', 'grading'],
  },
  {
    slug: 'two-doors',
    page: 'TwoDoors',
    date: '2026-12-26',
    title: 'Two doors our sandbox left open',
    summary: 'No network, no host files, a cleared environment. A command inside could still read the host’s variables through /proc, and the kernel’s keyrings were never walled off at all.',
    description: 'Two ways a bwrap sandbox still reached the host’s secrets, through /proc and the kernel keyrings, and how each was closed.',
    stands: 'Both closed. The self-check found them closed in a Cloud Run job on 26 Dec 2026.',
    tags: ['sandbox', 'linux'],
  },
  {
    slug: 'stop-before-the-call',
    page: 'StopBeforeTheCall',
    date: '2026-12-26',
    title: 'Stop the spending before the call',
    summary: 'A budget alert tells you what you already spent. The gate here reserves the worst case of every model call first, in the same transaction that writes the call down.',
    description: 'An admission gate that reserves the worst-case price of each model call before it is made, in one Firestore transaction.',
    stands: 'Built. Both paid runs went through it; neither reached the money cap.',
    tags: ['cost', 'state'],
  },
  {
    slug: 'killed-and-resumed',
    page: 'KilledAndResumed',
    date: '2026-12-26',
    title: 'Killed halfway, resumed from the log',
    summary: 'The program runs again from the top, and every finished call is answered from the record instead of being made. The hard parts were the files on disk and the process that is not quite dead.',
    description: 'Replay-based resume for an agent run: an event log, checkpoints of the files, a lease, a fence, and a test that kills the process.',
    stands: 'Built for one machine. A Cloud Run job cannot be resumed yet.',
    tags: ['state', 'reliability'],
  },
  {
    slug: 'one-job-two-permissions',
    page: 'OneJobTwoPermissions',
    date: '2026-12-26',
    title: 'One Cloud Run job, two permissions',
    summary: 'The whole run lives in one job whose identity may use the project’s Firestore and read one secret. What we asked the platform before trusting it, and the wall that is still missing.',
    description: 'Running agents in one Cloud Run job: two narrow grants, no retries, a self-check first, and the isolation still to build.',
    stands: 'Built, with two paid runs. Candidate code does not have its own identity yet.',
    tags: ['cloud', 'sandbox', 'cost'],
  },
];

export const TAGS = [...new Set(POSTS.flatMap((p) => p.tags))].sort();

/** The posts that carry `tag` (any, if null) and hold every word of `query` in their title, summary, description, state or tags. */
export function filterPosts(posts, query, tag) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  return posts.filter((p) => {
    if (tag && !p.tags.includes(tag)) return false;
    const text = [p.title, p.summary, p.description, p.stands, ...p.tags].join(' ').toLowerCase().replaceAll('’', "'");
    return words.every((w) => text.includes(w.replaceAll('’', "'")));
  });
}

/** The topic a post's tag link asks for (`?tag=`), or null if there is none by that name. */
export function tagFrom(search) {
  const asked = new URLSearchParams(search).get('tag');
  return TAGS.includes(asked) ? asked : null;
}

/** What the HTML head of a blog page needs, by the page's folder; null for a page that is not the blog's. */
export function headOf(folder) {
  if (folder === 'blog') {
    return {
      title: 'Engineering blog', type: 'website', card: 'blog',
      description: 'How Agent Lab runs agents it does not trust: sandboxes, a hidden check, spending caps, resume and Cloud Run. What is built, and what is not yet.',
    };
  }
  const post = POSTS.find((p) => folder === `blog/${p.slug}`);
  return post ? { title: post.title, type: 'article', card: `blog-${post.slug}`, description: post.description } : null;
}
