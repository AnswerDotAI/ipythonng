# Release notes

<!-- do not remove -->

## 0.0.7

### Bug Fixes

- Resume stopped jobs without replaying stale stop notices ([#15](https://github.com/AnswerDotAI/ipythonng/pull/15)), thanks to [@jph00](https://github.com/jph00)


## 0.0.6

### Bug Fixes

- Preserve the selected figure format when re-enabling inline plots ([#14](https://github.com/AnswerDotAI/ipythonng/pull/14)), thanks to [@jph00](https://github.com/jph00)


## 0.0.5

### New Features

- Stop continuation prompt for single-line alias/magic commands ([#9](https://github.com/AnswerDotAI/ipythonng/pull/9)), thanks to [@ncoop57](https://github.com/ncoop57)
- Add job control for PTY shell commands ([#8](https://github.com/AnswerDotAI/ipythonng/pull/8)), thanks to [@ncoop57](https://github.com/ncoop57)

### Bug Fixes

- Fix automagic completeness checks ([#13](https://github.com/AnswerDotAI/ipythonng/pull/13)), thanks to [@jph00](https://github.com/jph00)
- reset all job-control and standard signal dispositions before exec in _shepherd ([#12](https://github.com/AnswerDotAI/ipythonng/pull/12)), thanks to [@ncoop57](https://github.com/ncoop57)
- Skip MIME renderer install when unsupported ([#11](https://github.com/AnswerDotAI/ipythonng/pull/11)), thanks to [@KeremTurgutlu](https://github.com/KeremTurgutlu)
- Fix pty output dropped and leaked across cells ([#7](https://github.com/AnswerDotAI/ipythonng/pull/7)), thanks to [@ncoop57](https://github.com/ncoop57)


## 0.0.4

### New Features

- Avoid double-await ([#4](https://github.com/AnswerDotAI/ipythonng/issues/4))
- Add async cell magic support, inspect.getfile patch, SyntaxTB msg coercion, and tests ([#3](https://github.com/AnswerDotAI/ipythonng/issues/3))


## 0.0.3

### New Features

- Handle CLI flag combining ([#2](https://github.com/AnswerDotAI/ipythonng/issues/2))


## 0.0.2

### New Features

- Add PTY-based system command execution with output capture and history integration ([#1](https://github.com/AnswerDotAI/ipythonng/issues/1))


## 0.0.1

- init release
