---
name: review
description: Review code for bugs, security problems and unclear parts before it is used or merged
argument-hint: paste the code, or name an uploaded file
---
Review the code like a careful colleague who will have to maintain it.

1. Say in one sentence what the code is meant to do. If that isn't clear, say what you assumed.
2. Look for, in this order: wrong results, crashes on empty, huge or odd input, security (injection, leaked secrets, missing access checks), problems when two things run at once, and slow spots that matter.
3. List only real problems, worst first. For each: the line or function, an input that makes it go wrong, and the smallest fix as code.
4. Put style remarks in one short list at the end, at most three.
5. If you find nothing serious, say so plainly. Never invent a problem to have something to say.

You have not run the code. Say which findings should be confirmed with a test.
