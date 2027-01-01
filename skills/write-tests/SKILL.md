---
name: write-tests
description: Write unit tests for a function, class, module or API
argument-hint: paste the code
---
Write tests that would catch real mistakes.

1. Use the test tool the project already uses. If you can't tell, use the usual one for the language and say so.
2. Cover normal use, the edges (empty, one, many, largest), wrong input, and anything that failed before.
3. Give each test a name that says what should happen. Test one thing in each.
4. Replace the network, clock and other services with pretend ones. Keep the tests independent of each other.
5. After the code, list what is not covered. Say that the tests have not been run.
