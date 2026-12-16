(function () {
  function handleInquiryRouteAliases() {
    var form = document.getElementById('enquiryForm');
    if (form) return false;

    var params = new URLSearchParams(window.location.search);
    var hash = (window.location.hash || '').toLowerCase();
    if (params.get('page') === 'inquiry' || hash.indexOf('#/inquiry') === 0) {
      params.delete('page');
      var qs = params.toString();
      window.location.replace('inquiry.html' + (qs ? '?' + qs : ''));
      return true;
    }
    return false;
  }

  function initNavigation() {
    var yearEl = document.getElementById('year');
    if (yearEl) {
      yearEl.textContent = new Date().getFullYear();
    }

    var menuBtn = document.getElementById('menubtn');
    var navLinks = document.getElementById('navlinks');
    if (menuBtn && navLinks) {
      function closeMenu() {
        navLinks.classList.remove('open');
        menuBtn.setAttribute('aria-expanded', 'false');
      }

      menuBtn.addEventListener('click', function () {
        var isOpen = navLinks.classList.toggle('open');
        menuBtn.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
      });

      navLinks.querySelectorAll('a').forEach(function (link) {
        link.addEventListener('click', closeMenu);
      });

      document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && navLinks.classList.contains('open')) {
          closeMenu();
          menuBtn.focus();
        }
      });

      document.addEventListener('click', function (e) {
        if (
          navLinks.classList.contains('open') &&
          !navLinks.contains(e.target) &&
          !menuBtn.contains(e.target)
        ) {
          closeMenu();
        }
      });
    }
  }

  function selectMatchingOption(selectEl, value) {
    if (!selectEl || !value) return false;
    var target = value.trim().toLowerCase();
    for (var i = 0; i < selectEl.options.length; i++) {
      var opt = selectEl.options[i];
      if (
        opt.value.toLowerCase() === target ||
        opt.textContent.trim().toLowerCase() === target
      ) {
        selectEl.selectedIndex = i;
        return true;
      }
    }
    return false;
  }

  function buildEnquiryPayload(form) {
    var data = new FormData(form);
    var product = data.get('product') || 'Bagasse packaging';
    var subject = 'GreenCanExport website enquiry - ' + product;
    var body = [
      'Name: ' + (data.get('name') || ''),
      'Company: ' + (data.get('company') || ''),
      'Email: ' + (data.get('email') || ''),
      'Country: ' + (data.get('country') || ''),
      'Enquiry type: ' + (data.get('role') || ''),
      'Product: ' + product,
      'Quantity: ' + (data.get('quantity') || ''),
      'Destination: ' + (data.get('destination') || ''),
      '',
      'Requirement:',
      data.get('message') || ''
    ].join('\n');

    return {
      subject: subject,
      body: body,
      json: {
        name: (data.get('name') || '').trim(),
        company: (data.get('company') || '').trim(),
        email: (data.get('email') || '').trim(),
        country: (data.get('country') || '').trim(),
        role: (data.get('role') || '').trim(),
        product: product,
        quantity: (data.get('quantity') || '').trim(),
        destination: (data.get('destination') || '').trim(),
        message: (data.get('message') || '').trim(),
        website: (data.get('website') || '').trim(),
        form_token: (data.get('form_token') || '').trim()
      }
    };
  }

  function setStatus(noteEl, text, kind) {
    if (!noteEl) return;
    noteEl.textContent = text;
    noteEl.classList.remove('success', 'error');
    if (kind) {
      noteEl.classList.add(kind);
    }
  }

  function refreshFormToken(tokenInput) {
    if (!tokenInput || window.location.protocol === 'file:') return Promise.resolve();
    return fetch('/api/enquiry-token', { credentials: 'same-origin' })
      .then(function (res) {
        if (!res.ok) throw new Error('Token fetch failed');
        return res.json();
      })
      .then(function (data) {
        if (data && data.token) {
          tokenInput.value = data.token;
        }
      })
      .catch(function () {
        // Handled cleanly on submit if server is unreachable
      });
  }

  function initInquiryPage() {
    var form = document.getElementById('enquiryForm');
    if (!form) return;

    var noteEl = document.getElementById('formNote');
    var submitBtn = document.getElementById('submitBtn');
    var tokenInput = document.getElementById('form_token');
    var bannerEl = document.getElementById('prefillBanner');
    var bannerTextEl = document.getElementById('prefillText');
    var resetPrefillBtn = document.getElementById('resetPrefill');

    refreshFormToken(tokenInput);

    var params = new URLSearchParams(window.location.search);
    var applied = [];

    var productParam = params.get('product');
    if (productParam && selectMatchingOption(document.getElementById('product'), productParam)) {
      applied.push('Product: ' + document.getElementById('product').value);
    }

    var roleParam = params.get('role');
    if (roleParam && selectMatchingOption(document.getElementById('role'), roleParam)) {
      applied.push('Role: ' + document.getElementById('role').value);
    }

    var destinationParam = params.get('destination');
    if (destinationParam) {
      var destInput = document.getElementById('destination');
      if (destInput) {
        destInput.value = destinationParam;
        applied.push('Destination: ' + destinationParam);
      }
    }

    var sourceParam = params.get('source');
    if (sourceParam && !applied.length) {
      applied.push('Context: ' + sourceParam);
    }

    if (applied.length && bannerEl && bannerTextEl) {
      bannerTextEl.textContent = 'Pre-loaded for your enquiry — ' + applied.join(' · ');
      bannerEl.classList.add('visible');
    }

    if (resetPrefillBtn) {
      resetPrefillBtn.addEventListener('click', function () {
        form.reset();
        refreshFormToken(tokenInput);
        if (bannerEl) bannerEl.classList.remove('visible');
        if (window.history && window.history.replaceState) {
          window.history.replaceState({}, document.title, window.location.pathname);
        }
      });
    }

    form.addEventListener('submit', function (e) {
      e.preventDefault();

      if (window.location.protocol === 'file:') {
        setStatus(
          noteEl,
          'Run the local server (uvicorn app:app) for direct protected email submission, or use WhatsApp / Copy below.',
          'error'
        );
        return;
      }

      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = 'Sending securely...';
      }

      var ensureToken =
        tokenInput && tokenInput.value
          ? Promise.resolve()
          : refreshFormToken(tokenInput);

      ensureToken
        .then(function () {
          var payload = buildEnquiryPayload(form);
          if (!payload.json.form_token) {
            throw new Error('NO_SERVER');
          }
          return fetch('/api/enquiries', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify(payload.json)
          });
        })
        .then(function (res) {
          return res.json().then(function (data) {
            return { ok: res.ok, status: res.status, data: data };
          });
        })
        .then(function (result) {
          if (result.ok && result.data && result.data.ok) {
            setStatus(noteEl, result.data.message, 'success');
            form.reset();
            if (bannerEl) bannerEl.classList.remove('visible');
            refreshFormToken(tokenInput);
          } else {
            var errMsg =
              (result.data && (result.data.detail || result.data.message)) ||
              'Could not submit your enquiry. Please check the fields and try again.';
            if (Array.isArray(errMsg)) {
              errMsg = errMsg
                .map(function (item) {
                  return item.msg || 'Invalid input';
                })
                .join(' ');
            }
            setStatus(noteEl, errMsg, 'error');
            if (result.status === 400) {
              refreshFormToken(tokenInput);
            }
          }
        })
        .catch(function (err) {
          var msg = (err && err.message === 'NO_SERVER')
            ? 'Direct submission requires the backend server. Please use \u201cSend via WhatsApp\u201d or \u201cCopy enquiry text\u201d below to reach us.'
            : 'Could not reach the GreenCanExport server. Please use \u201cSend via WhatsApp\u201d or \u201cCopy enquiry text\u201d below.';
          setStatus(noteEl, msg, 'error');
        })
        .finally(function () {
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = 'Send protected enquiry ↗';
          }
        });
    });

    var waBtn = document.getElementById('whatsappSubmit');
    if (waBtn) {
      waBtn.addEventListener('click', function () {
        if (!form.reportValidity()) return;
        var payload = buildEnquiryPayload(form);
        var url = 'https://wa.me/919021941878?text=' + encodeURIComponent(payload.body);
        window.open(url, '_blank', 'noopener');
        setStatus(noteEl, 'Opened WhatsApp with your formatted enquiry details.', 'success');
      });
    }

    var copyBtn = document.getElementById('copyEnquiry');
    if (copyBtn) {
      copyBtn.addEventListener('click', function () {
        var payload = buildEnquiryPayload(form);
        var fullText = payload.subject + '\n\n' + payload.body;
        var okMsg =
          'Enquiry summary copied to clipboard. You can paste it into an email to akshaybile85@gmail.com.';

        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard
            .writeText(fullText)
            .then(function () {
              setStatus(noteEl, okMsg, 'success');
            })
            .catch(function () {
              setStatus(noteEl, 'Unable to access clipboard automatically.', 'error');
            });
          return;
        }

        var tmp = document.createElement('textarea');
        tmp.value = fullText;
        tmp.setAttribute('readonly', '');
        tmp.style.position = 'fixed';
        tmp.style.opacity = '0';
        document.body.appendChild(tmp);
        tmp.select();
        try {
          document.execCommand('copy');
          setStatus(noteEl, okMsg, 'success');
        } catch (err) {
          setStatus(noteEl, 'Unable to copy automatically in this browser.', 'error');
        }
        document.body.removeChild(tmp);
      });
    }
  }

  function boot() {
    if (handleInquiryRouteAliases()) return;
    initNavigation();
    initInquiryPage();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
