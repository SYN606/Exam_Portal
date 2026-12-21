function examApp() {
  const root = document.getElementById('exam-app-root');
  const ds = root ? root.dataset : {};

  const parseJson = (raw, fallback) => {
    try {
      return raw ? JSON.parse(raw) : fallback;
    } catch (_) {
      return fallback;
    }
  };

  const participantId = ds.participantId || '';
  const initialQ = parseJson(ds.initialQuestion, null);
  const cache = {};
  if (initialQ && initialQ.id) {
    cache[initialQ.id] = initialQ;
  }

  const storageAnswersKey = `exam_answers_${participantId}`;
  const storageTextAnswersKey = `exam_text_answers_${participantId}`;
  const storagePendingKey = `exam_pending_${participantId}`;
  const storageReviewKey = `exam_review_${participantId}`;

  const serverAnswers = parseJson(ds.savedAnswers, {});
  const serverTextAnswers = parseJson(ds.savedTextAnswers, {});
  let localAnswers = {};
  let localTextAnswers = {};
  let pendingAnswers = {};
  let reviewMap = {};
  try {
    localAnswers = JSON.parse(localStorage.getItem(storageAnswersKey) || '{}');
    localTextAnswers = JSON.parse(localStorage.getItem(storageTextAnswersKey) || '{}');
    pendingAnswers = JSON.parse(localStorage.getItem(storagePendingKey) || '{}');
    reviewMap = JSON.parse(localStorage.getItem(storageReviewKey) || '{}');
  } catch (_) { }

  const mergedAnswers = Object.assign({}, serverAnswers, localAnswers, pendingAnswers);
  const mergedTextAnswers = Object.assign({}, serverTextAnswers, localTextAnswers);

  const urls = {
    getQuestion: ds.urlGetQuestion || '',
    saveAnswer: ds.urlSaveAnswer || '',
    leave: ds.urlLeave || '',
    submit: ds.urlSubmit || '',
    warning: ds.urlWarning || '',
    result: ds.urlResult || '/',
  };

  const proctoringEnabled = ds.proctoringEnabled !== 'false';
  const configuredMaxWarnings = Number(ds.maxWarnings) || 3;

  return {
    currentIndex: 0,
    questions: parseJson(ds.questionIds, []),
    questionCache: cache,
    loadingQuestion: false,
    userAnswers: mergedAnswers,
    userTextAnswers: mergedTextAnswers,
    pendingAnswers: pendingAnswers,
    markedForReview: reviewMap,
    participantId: participantId,
    csrfToken: ds.csrfToken || '',
    timeLeft: Number(ds.remainingSeconds) || 0,
    timerInterval: null,
    devtoolsCheckInterval: null,
    flushInterval: null,
    resizeCheckTimer: null,
    retryTimers: {},
    textDebounceTimers: {},
    saveSeq: {},
    inFlightQuestions: {},
    pendingQuestionFetches: 0,
    _listeners: [],
    questionEnteredAt: Date.now(),
    proctoringEnabled: proctoringEnabled,
    warningCount: Number(ds.initialWarningCount) || 0,
    maxWarnings: configuredMaxWarnings,
    lastBlurTime: 0,
    lastWarningReason: '',
    showWarningModal: false,
    showMobilePalette: false,
    showSubmitModal: false,
    showLeaveModal: false,
    fullscreenActive: !proctoringEnabled,
    hasStartedFullscreen: !proctoringEnabled,
    fullscreenError: '',
    isDark: document.documentElement.classList.contains('dark'),
    isSubmitting: false,
    saveStatus: 'saved',
    paletteFilter: 'all',
    fontSizeLevel: 1,
    submitReason: 'Evaluating answers and finalizing your submission.',

    get answeredCount() {
      return this.questions.filter((q) => this.isAnswered(q.id)).length;
    },

    get progressPercent() {
      if (!this.questions.length) return 0;
      return Math.round((this.answeredCount / this.questions.length) * 100);
    },

    get questionTextClass() {
      return ['text-base sm:text-lg', 'text-lg sm:text-xl', 'text-xl sm:text-2xl'][this.fontSizeLevel] || 'text-lg sm:text-xl';
    },

    get optionTextClass() {
      return ['text-xs sm:text-sm', 'text-sm sm:text-base', 'text-base sm:text-lg'][this.fontSizeLevel] || 'text-sm sm:text-base';
    },

    formatRichText(raw) {
      if (!raw) return '';
      const escaped = String(raw)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
      const blocks = [];
      const withTokens = escaped.replace(/```([a-zA-Z0-9_+-]*)\r?\n?([\s\S]*?)```/g, (_, _lang, code) => {
        const idx = blocks.length;
        const trimmed = code.replace(/^\r?\n|\r?\n$/g, '');
        blocks.push(`<pre class="exam-code-block"><code>${trimmed}</code></pre>`);
        return `@@CODEBLOCK_${idx}@@`;
      });
      const withInline = withTokens.replace(/`([^`\n]+)`/g, '<code class="exam-inline-code">$1</code>');
      let html = withInline.replace(/\r\n/g, '\n').replace(/\n/g, '<br>');
      blocks.forEach((blk, idx) => {
        html = html.replace(`@@CODEBLOCK_${idx}@@`, blk);
      });
      return html;
    },

    increaseFont() {
      if (this.fontSizeLevel < 2) this.fontSizeLevel++;
    },

    decreaseFont() {
      if (this.fontSizeLevel > 0) this.fontSizeLevel--;
    },

    shouldShowInPalette(q) {
      if (this.paletteFilter === 'marked') return this.isMarked(q.id);
      if (this.paletteFilter === 'unanswered') return !this.isAnswered(q.id);
      return true;
    },

    get currentQuestion() {
      const meta = this.questions[this.currentIndex];
      if (!meta) return { id: null, text: '', options: [] };
      return this.questionCache[meta.id] || { id: meta.id, text: '', options: [] };
    },

    get formattedTime() {
      const m = Math.floor(Math.max(0, this.timeLeft) / 60);
      const s = Math.max(0, this.timeLeft) % 60;
      return `${m}:${s.toString().padStart(2, '0')}`;
    },

    toggleExamTheme() {
      if (typeof togglePortalTheme === 'function') {
        togglePortalTheme();
      } else {
        const dark = document.documentElement.classList.toggle('dark');
        localStorage.setItem('theme', dark ? 'dark' : 'light');
      }
      this.isDark = document.documentElement.classList.contains('dark');
    },

    enterFullscreen() {
      this.fullscreenError = '';
      const el = document.documentElement;
      const req = el.requestFullscreen || el.webkitRequestFullscreen || el.msRequestFullscreen;
      if (req) {
        Promise.resolve(req.call(el)).then(() => {
          this.fullscreenActive = true;
          this.hasStartedFullscreen = true;
        }).catch(() => {
          this.fullscreenActive = false;
          this.fullscreenError = 'Fullscreen permission was denied. Please allow fullscreen in your browser to continue.';
        });
      } else {
        this.fullscreenActive = true;
        this.hasStartedFullscreen = true;
      }
    },

    isAnswered(questionId) {
      return Boolean(this.userAnswers[questionId]) || Boolean((this.userTextAnswers[questionId] || '').trim());
    },

    isMarked(questionId) {
      return Boolean(this.markedForReview[questionId]);
    },

    toggleMarkForReview() {
      const qid = this.currentQuestion.id;
      if (!qid) return;
      if (this.markedForReview[qid]) {
        delete this.markedForReview[qid];
      } else {
        this.markedForReview[qid] = true;
      }
      try {
        localStorage.setItem(storageReviewKey, JSON.stringify(this.markedForReview));
      } catch (_) { }
    },

    getPaletteClass(index) {
      const q = this.questions[index];
      const isCurrent = this.currentIndex === index;
      const isAns = this.isAnswered(q.id);
      const isRev = this.isMarked(q.id);

      if (isCurrent) {
        return 'ring-2 ring-indigo-600 bg-indigo-600 text-white font-bold shadow';
      }
      if (isRev && isAns) {
        return 'bg-purple-600 text-white font-semibold ring-2 ring-emerald-400';
      }
      if (isRev) {
        return 'bg-purple-500 text-white font-semibold hover:bg-purple-600';
      }
      if (isAns) {
        return 'bg-emerald-500 text-white font-semibold hover:bg-emerald-600';
      }
      return 'bg-white text-gray-700 border border-gray-200 hover:bg-indigo-50 hover:text-indigo-600 font-medium';
    },

    persistLocal() {
      try {
        localStorage.setItem(storageAnswersKey, JSON.stringify(this.userAnswers));
        localStorage.setItem(storageTextAnswersKey, JSON.stringify(this.userTextAnswers));
        localStorage.setItem(storagePendingKey, JSON.stringify(this.pendingAnswers));
      } catch (_) { }
    },

    clearLocalStorage() {
      try {
        localStorage.removeItem(storageAnswersKey);
        localStorage.removeItem(storageTextAnswersKey);
        localStorage.removeItem(storagePendingKey);
        localStorage.removeItem(storageReviewKey);
      } catch (_) { }
    },

    selectOption(optionId) {
      const qid = this.currentQuestion.id;
      if (!qid) return;
      this.userAnswers[qid] = optionId;
      this.pendingAnswers[qid] = optionId;
      this.persistLocal();
      this.saveAnswerAjax(qid, optionId);
    },

    updateTextAnswer(value) {
      const qid = this.currentQuestion.id;
      if (!qid) return;
      this.userTextAnswers[qid] = value;
      this.persistLocal();
      if (this.textDebounceTimers[qid]) {
        clearTimeout(this.textDebounceTimers[qid]);
      }
      this.saveStatus = 'saving';
      this.textDebounceTimers[qid] = setTimeout(() => {
        delete this.textDebounceTimers[qid];
        this.saveAnswerAjax(qid, null, 0, value);
      }, 600);
    },

    clearResponse() {
      const qid = this.currentQuestion.id;
      if (!qid || !this.isAnswered(qid)) return;
      if (this.currentQuestion.question_type === 'DESCRIPTIVE') {
        if (this.textDebounceTimers[qid]) {
          clearTimeout(this.textDebounceTimers[qid]);
          delete this.textDebounceTimers[qid];
        }
        delete this.userTextAnswers[qid];
        this.persistLocal();
        this.saveAnswerAjax(qid, null, 0, '');
        return;
      }
      delete this.userAnswers[qid];
      this.pendingAnswers[qid] = null;
      this.persistLocal();
      this.saveAnswerAjax(qid, null);
    },

    saveAndNext() {
      if (this.currentIndex + 1 < this.questions.length) {
        this.goToQuestion(this.currentIndex + 1);
      }
    },

    consumeTimeDelta() {
      const now = Date.now();
      const delta = Math.max(0, Math.round((now - (this.questionEnteredAt || now)) / 1000));
      this.questionEnteredAt = now;
      return delta;
    },

    goToQuestion(idx) {
      if (idx < 0 || idx >= this.questions.length) return;
      this.currentIndex = idx;
      this.questionEnteredAt = Date.now();
      const meta = this.questions[idx];
      if (!meta || this.questionCache[meta.id] || this.inFlightQuestions[meta.id]) return;

      this.inFlightQuestions[meta.id] = true;
      this.pendingQuestionFetches++;
      this.loadingQuestion = true;
      fetch(urls.getQuestion, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': this.csrfToken,
        },
        body: JSON.stringify({
          participant_id: this.participantId,
          question_id: meta.id,
        }),
      })
        .then((res) => res.json())
        .then((data) => {
          if (data && data.exam_inactive && data.redirect_url) {
            this.isSubmitting = true;
            this.clearTimers();
            this.clearLocalStorage();
            window.location.href = data.redirect_url;
            return;
          }
          if (data && data.id) {
            this.questionCache[data.id] = data;
          }
        })
        .catch(() => { })
        .finally(() => {
          delete this.inFlightQuestions[meta.id];
          this.pendingQuestionFetches = Math.max(0, this.pendingQuestionFetches - 1);
          this.loadingQuestion = this.pendingQuestionFetches > 0;
        });
    },

    saveAnswerAjax(qid, optId, attempt = 0, textAnswer = undefined) {
      if (this.retryTimers[qid]) {
        clearTimeout(this.retryTimers[qid]);
        delete this.retryTimers[qid];
      }
      const seq = (this.saveSeq[qid] || 0) + 1;
      this.saveSeq[qid] = seq;

      if (!navigator.onLine) {
        this.saveStatus = 'offline';
        return Promise.resolve();
      }
      this.saveStatus = 'saving';
      const payload = {
        participant_id: this.participantId,
        question_id: qid,
        time_spent_delta: this.consumeTimeDelta(),
      };
      if (textAnswer !== undefined) {
        payload.text_answer = textAnswer;
      } else {
        payload.selected_option = optId;
      }
      return fetch(urls.saveAnswer, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': this.csrfToken,
        },
        body: JSON.stringify(payload),
      })
        .then((res) => {
          if (!res.ok) {
            return res.json().catch(() => ({})).then((errData) => {
              if (errData && errData.exam_inactive && errData.redirect_url) {
                this.isSubmitting = true;
                this.clearTimers();
                this.clearLocalStorage();
                window.location.href = errData.redirect_url;
                return;
              }
              throw new Error('Save failed');
            });
          }
          if (this.saveSeq[qid] === seq) {
            delete this.pendingAnswers[qid];
            this.persistLocal();
          }
          this.saveStatus = Object.keys(this.pendingAnswers).length > 0 ? 'saving' : 'saved';
        })
        .catch(() => {
          if (this.saveSeq[qid] !== seq) return;
          if (!navigator.onLine) {
            this.saveStatus = 'offline';
          } else if (attempt < 2 && !this.isSubmitting) {
            this.retryTimers[qid] = setTimeout(() => {
              delete this.retryTimers[qid];
              if (this.saveSeq[qid] === seq && !this.isSubmitting) {
                this.saveAnswerAjax(qid, optId, attempt + 1, textAnswer);
              }
            }, 1500);
          } else {
            this.saveStatus = 'error';
          }
        });
    },

    flushPendingSaves(force = false) {
      if (!navigator.onLine || (this.isSubmitting && !force)) return Promise.resolve();
      const entries = Object.entries(this.pendingAnswers);
      if (!entries.length) return Promise.resolve();
      return Promise.all(
        entries.map(([qid, optId]) => this.saveAnswerAjax(Number(qid), optId, 2))
      );
    },

    addManagedListener(target, event, handler) {
      target.addEventListener(event, handler);
      this._listeners.push([target, event, handler]);
    },

    clearTimers() {
      if (this.timerInterval) { clearInterval(this.timerInterval); this.timerInterval = null; }
      if (this.devtoolsCheckInterval) { clearInterval(this.devtoolsCheckInterval); this.devtoolsCheckInterval = null; }
      if (this.flushInterval) { clearInterval(this.flushInterval); this.flushInterval = null; }
      if (this.resizeCheckTimer) { clearTimeout(this.resizeCheckTimer); this.resizeCheckTimer = null; }
      Object.values(this.retryTimers).forEach((t) => clearTimeout(t));
      this.retryTimers = {};
      Object.values(this.textDebounceTimers).forEach((t) => clearTimeout(t));
      this.textDebounceTimers = {};
      this._listeners.forEach(([target, event, handler]) => {
        target.removeEventListener(event, handler);
      });
      this._listeners = [];
    },

    leaveExam() {
      if (this.isSubmitting) return;
      this.isSubmitting = true;
      this.submitReason = 'Expiring exam session and saving your progress...';
      this.clearTimers();

      this.flushPendingSaves(true).finally(() => {
        fetch(urls.leave, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': this.csrfToken,
          },
          body: JSON.stringify({
            participant_id: this.participantId,
          }),
        })
          .then((res) => res.json())
          .then((data) => {
            this.clearLocalStorage();
            window.location.href = (data && data.redirect_url) || urls.result;
          })
          .catch(() => {
            window.location.href = urls.result;
          });
      });
    },

    submitExam(reason = '') {
      if (this.isSubmitting) return;
      this.isSubmitting = true;
      if (reason) {
        this.submitReason = reason;
      }
      this.clearTimers();

      fetch(urls.submit, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': this.csrfToken,
        },
        body: JSON.stringify({
          answers: this.userAnswers,
          text_answers: this.userTextAnswers,
          participant_id: this.participantId,
          reason: reason,
          final_question_id: this.currentQuestion.id,
          time_spent_delta: this.consumeTimeDelta(),
        }),
      })
        .then((res) => res.json())
        .then((data) => {
          this.clearLocalStorage();
          if (data.redirect_url) {
            window.location.href = data.redirect_url;
            return;
          }
          window.location.href = urls.result;
        })
        .catch(() => {
          window.location.href = urls.result;
        });
    },

    handleSuspiciousActivity(reason, immediate = false) {
      if (this.isSubmitting || !this.proctoringEnabled) return;

      const now = Date.now();
      if (!immediate && now - this.lastBlurTime < 1500) return;
      this.lastBlurTime = now;
      this.lastWarningReason = reason;

      if (immediate) {
        this.isSubmitting = true;
        this.submitReason = `Suspicious Activity: ${reason}`;
      }

      const preFlush = (immediate || this.warningCount + 1 >= this.maxWarnings)
        ? this.flushPendingSaves(true)
        : Promise.resolve();

      preFlush.finally(() => fetch(urls.warning, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': this.csrfToken,
        },
        body: JSON.stringify({
          participant_id: this.participantId,
          reason: reason,
          immediate: immediate,
        }),
      })
        .then((res) => res.json())
        .then((data) => {
          if (typeof data.warning_count === 'number') {
            this.warningCount = data.warning_count;
          } else {
            this.warningCount++;
          }

          if (data.auto_submitted) {
            this.isSubmitting = true;
            this.clearTimers();
            this.clearLocalStorage();
            window.location.href = data.redirect_url || urls.result;
          } else {
            this.showWarningModal = true;
          }
        })
        .catch(() => {
          this.warningCount++;
          if (immediate || this.warningCount >= this.maxWarnings) {
            this.submitExam(`Auto-submitted: ${reason}`);
          } else {
            this.showWarningModal = true;
          }
        }));
    },

    handleKeydown(e) {
      const key = (e.key || '').toUpperCase();
      const isMod = e.ctrlKey || e.metaKey;
      const isF12 = e.key === 'F12' || e.keyCode === 123;
      const isInspect = isMod && e.shiftKey && ['I', 'J', 'C', 'K'].includes(key);
      const isDevShortcut = isMod && ['U', 'S', 'P'].includes(key);
      const isClipboardShortcut = isMod && ['C', 'X', 'V', 'A'].includes(key);
      const isPrintScreen = e.key === 'PrintScreen' || e.keyCode === 44;

      if (isF12 || isInspect || isDevShortcut) {
        e.preventDefault();
        e.stopPropagation();
        this.handleSuspiciousActivity('Developer tools / inspect / print shortcut blocked.', true);
        return;
      }

      if (isClipboardShortcut || isPrintScreen) {
        e.preventDefault();
        e.stopPropagation();
        if (isPrintScreen) {
          this.handleSuspiciousActivity('Screenshot attempt detected.', false);
        }
        return;
      }

      const isTypingTarget = e.target && (e.target.tagName === 'TEXTAREA' || e.target.tagName === 'INPUT');
      if (!isTypingTarget && this.fullscreenActive && !this.showWarningModal && !this.showSubmitModal && !this.showLeaveModal && !this.showMobilePalette) {
        if (e.key === 'ArrowRight' && this.currentIndex + 1 < this.questions.length) {
          this.goToQuestion(this.currentIndex + 1);
        } else if (e.key === 'ArrowLeft' && this.currentIndex > 0) {
          this.goToQuestion(this.currentIndex - 1);
        } else if (key === 'M') {
          this.toggleMarkForReview();
        } else if (['1', '2', '3', '4'].includes(key)) {
          const optIdx = parseInt(key, 10) - 1;
          const opts = this.currentQuestion.options || [];
          if (opts[optIdx]) this.selectOption(opts[optIdx].id);
        } else if (['A', 'B', 'C', 'D'].includes(key) && !isMod) {
          const optIdx = key.charCodeAt(0) - 65;
          const opts = this.currentQuestion.options || [];
          if (opts[optIdx]) this.selectOption(opts[optIdx].id);
        }
      }
    },

    init() {
      this.questionEnteredAt = Date.now();
      this.deadlineAt = Date.now() + Math.max(0, Number(this.timeLeft) || 0) * 1000;
      const syncTimer = () => {
        const secs = Math.max(0, Math.ceil((this.deadlineAt - Date.now()) / 1000));
        this.timeLeft = secs;
        if (secs <= 0 && !this.isSubmitting) {
          clearInterval(this.timerInterval);
          this.timerInterval = null;
          this.submitExam('Time is up! Exam auto-submitted.');
        }
      };
      syncTimer();
      this.timerInterval = setInterval(syncTimer, 500);

      if (this.proctoringEnabled) {
        const onFullscreenChange = () => {
          const fsEl = document.fullscreenElement || document.webkitFullscreenElement;
          this.fullscreenActive = Boolean(fsEl);
          if (!fsEl && this.hasStartedFullscreen && !this.isSubmitting) {
            this.handleSuspiciousActivity('Exited fullscreen mode.', false);
          }
        };
        this.addManagedListener(document, 'fullscreenchange', onFullscreenChange);
        this.addManagedListener(document, 'webkitfullscreenchange', onFullscreenChange);

        this.addManagedListener(document, 'visibilitychange', () => {
          if (document.hidden && this.hasStartedFullscreen) {
            this.handleSuspiciousActivity('Tab switch detected.', false);
          }
        });

        this.addManagedListener(window, 'blur', () => {
          if (this.hasStartedFullscreen) {
            this.handleSuspiciousActivity('Window focus lost.', false);
          }
        });

        const DEVTOOLS_THRESHOLD = 200;
        if (window.matchMedia && window.matchMedia('(pointer: fine)').matches) {
          this.addManagedListener(window, 'resize', () => {
            if (this.isSubmitting || !this.hasStartedFullscreen || !this.fullscreenActive) return;
            if (this.resizeCheckTimer) clearTimeout(this.resizeCheckTimer);
            this.resizeCheckTimer = setTimeout(() => {
              if (this.isSubmitting || !this.fullscreenActive) return;
              const widthDiff = window.outerWidth - window.innerWidth > DEVTOOLS_THRESHOLD;
              const heightDiff = window.outerHeight - window.innerHeight > DEVTOOLS_THRESHOLD;
              if (widthDiff || heightDiff) {
                this.handleSuspiciousActivity('Developer tools window opened.', true);
              }
            }, 300);
          });
        }

        this.devtoolsCheckInterval = setInterval(() => {
          if (this.isSubmitting || !this.hasStartedFullscreen) return;
          const start = performance.now();
          debugger;
          if (performance.now() - start > 100) {
            clearInterval(this.devtoolsCheckInterval);
            this.handleSuspiciousActivity('Developer tools debugger detected.', true);
          }
        }, 1500);

        const preventDefaultHandler = (e) => e.preventDefault();
        this.addManagedListener(document, 'contextmenu', preventDefaultHandler);
        ['copy', 'cut', 'paste', 'selectstart', 'dragstart'].forEach((evt) => {
          this.addManagedListener(document, evt, preventDefaultHandler);
        });
      }

      this.addManagedListener(window, 'beforeunload', (e) => {
        if (!this.isSubmitting) {
          e.preventDefault();
          e.returnValue = '';
        }
      });
      this.addManagedListener(window, 'pagehide', () => this.clearTimers());

      this.flushPendingSaves();
      this.addManagedListener(window, 'online', () => this.flushPendingSaves());
      this.addManagedListener(window, 'offline', () => { this.saveStatus = 'offline'; });
      this.flushInterval = setInterval(() => this.flushPendingSaves(), 10000);
    },
  };
}
