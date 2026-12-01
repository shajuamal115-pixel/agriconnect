// AgriConnect Lab 2 interactions. The script safely initializes on either page.
document.addEventListener('DOMContentLoaded', () => {
    initializeMarketplaceSearch();
    initializePriceCalculators();
    initializeCommunityForm();
    initializeTipsToggle();
    initializeProductImageUpload();
    initializeProductPdfUpload();
});

// Filter the existing product cards by name, category, and farmer location.
function initializeMarketplaceSearch() {
    const form = document.querySelector('#marketplace-search-form');
    if (!form) return;

    const searchInput = form.querySelector('#product-search');
    const categorySelect = form.querySelector('#category');
    const locationInput = form.querySelector('#location');
    const feedback = document.querySelector('#search-feedback');
    const memoryFeedback = document.querySelector('#search-memory-feedback');
    const cards = Array.from(document.querySelectorAll('.market-product-card'));
    const availabilityRows = Array.from(document.querySelectorAll('.availability-product-row'));
    const sessionTokenForm = document.querySelector('#marketplace-session-token');
    const csrfToken = sessionTokenForm && sessionTokenForm.querySelector('[name="csrfmiddlewaretoken"]');
    let latestMemoryRequest = 0;

    function showMemoryFeedback(message, state) {
        if (!memoryFeedback) return;
        memoryFeedback.textContent = message;
        memoryFeedback.classList.toggle('is-error', state === 'error');
        memoryFeedback.classList.toggle('is-success', state === 'success');
        memoryFeedback.classList.toggle('is-pending', state === 'pending');
    }

    function filterProducts() {
        const query = searchInput.value.trim().toLowerCase();
        const selectedCategory = categorySelect.value.trim().toLowerCase();
        const location = locationInput.value.trim().toLowerCase();
        let visibleCount = 0;

        function matchesFilters(item) {
            const name = (item.dataset.productName || '').toLowerCase();
            const category = (item.dataset.category || '').trim().toLowerCase();
            const farmerLocation = (item.dataset.farmerLocation || '').toLowerCase();
            const categoryMatches = !selectedCategory || category === selectedCategory;
            const queryMatches = !query || name.includes(query) || category.includes(query);
            const locationMatches = !location || farmerLocation.includes(location);
            return categoryMatches && queryMatches && locationMatches;
        }

        cards.forEach((card) => {
            const matches = matchesFilters(card);
            card.hidden = !matches;
            if (matches) visibleCount += 1;
        });
        availabilityRows.forEach((row) => {
            row.hidden = !matchesFilters(row);
        });

        feedback.textContent = visibleCount === 0
            ? gettext('No matching products found. Try another name, category, or location.')
            : gettext('Showing') + ' ' + visibleCount + ' ' + gettext('of') + ' ' + cards.length + ' ' + gettext('products.');
    }

    async function rememberSearch() {
        if (!csrfToken || !form.dataset.memoryUrl) {
            showMemoryFeedback(gettext('Search preferences could not be saved.'), 'error');
            return;
        }
        const requestNumber = ++latestMemoryRequest;
        const body = new URLSearchParams({
            q: searchInput.value.trim(),
            category: categorySelect.value,
        });
        showMemoryFeedback(gettext('Saving search preference…'), 'pending');
        try {
            const response = await fetch(form.dataset.memoryUrl, {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8',
                    'X-CSRFToken': csrfToken.value,
                },
                body: body.toString(),
            });
            if (!response.ok) throw new Error('Search preference request failed.');
            const result = await response.json();
            if (!result || result.saved !== true) throw new Error('Search preference was not saved.');
            if (requestNumber === latestMemoryRequest) {
                showMemoryFeedback(gettext('Search preference saved.'), 'success');
            }
        } catch (error) {
            if (requestNumber === latestMemoryRequest) {
                showMemoryFeedback(gettext('Search still works, but the preference could not be saved.'), 'error');
            }
        }
    }

    form.addEventListener('submit', (event) => {
        event.preventDefault();
        filterProducts();
        rememberSearch();
    });
    [searchInput, categorySelect, locationInput].forEach((control) => {
        control.addEventListener('input', filterProducts);
        control.addEventListener('change', filterProducts);
    });
    categorySelect.addEventListener('change', rememberSearch);
    // Apply the restored session values to the product cards on page load.
    filterProducts();
}

// Calculate each product total and reject empty, non-whole, negative, or over-stock quantities.
function initializePriceCalculators() {
    document.querySelectorAll('.price-calculator').forEach((calculator) => {
        const input = calculator.querySelector('.quantity-input');
        const total = calculator.querySelector('.calculated-total');
        const error = calculator.querySelector('.calculator-error');
        const unitPrice = Number(input.dataset.unitPrice);
        const maximum = Number(input.dataset.maximum);

        function updateTotal() {
            const rawQuantity = input.value.trim();
            const quantity = Number(rawQuantity);
            const isValid = rawQuantity !== ''
                && Number.isFinite(quantity)
                && Number.isInteger(quantity)
                && quantity >= 1
                && quantity <= maximum;

            if (!isValid) {
                input.setAttribute('aria-invalid', 'true');
                error.textContent = interpolate(gettext('Enter a whole quantity from 1 to %(maximum)s.'), {maximum: maximum}, true);
                total.textContent = gettext('Estimated total: --');
                return;
            }

            input.removeAttribute('aria-invalid');
            error.textContent = '';
            total.textContent = gettext('Estimated total: Rs. ') + (unitPrice * quantity).toLocaleString('en-IN');
        }

        input.addEventListener('input', updateTotal);
        input.addEventListener('change', updateTotal);
        updateTotal();
    });
}

// Validate a discussion in the browser, then let Django save valid submissions.
function initializeCommunityForm() {
    const form = document.querySelector('#discussion-form');
    if (!form) return;

    const feedback = document.querySelector('#discussion-feedback');
    const topicSelect = form.querySelector('#id_topic');
    const titleInput = form.querySelector('#id_title');
    const messageInput = form.querySelector('#id_message');
    const requiredFields = [topicSelect, titleInput, messageInput];

    // Django still validates every submission; this only gives faster feedback.
    form.noValidate = true;

    function showFieldError(field, message) {
        const error = document.querySelector('#' + field.id + '-error');
        field.setAttribute('aria-invalid', message ? 'true' : 'false');
        error.textContent = message;
        error.hidden = !message;
    }

    requiredFields.forEach((field) => {
        field.addEventListener('input', () => {
            if (field.value.trim()) showFieldError(field, '');
            feedback.textContent = '';
            feedback.classList.remove('is-error', 'is-pending');
        });
        field.addEventListener('change', () => {
            if (field.value.trim()) showFieldError(field, '');
        });
    });

    form.addEventListener('submit', (event) => {
        feedback.textContent = '';
        feedback.classList.remove('is-error', 'is-pending');

        const messages = new Map([
            [topicSelect, gettext('Please choose a discussion topic.')],
            [titleInput, gettext('Please enter a discussion title.')],
            [messageInput, gettext('Please write your question or tip.')]
        ]);
        const invalidFields = requiredFields.filter((field) => !field.value.trim());

        requiredFields.forEach((field) => {
            showFieldError(field, messages.get(field) || '');
        });

        if (invalidFields.length) {
            event.preventDefault();
            feedback.textContent = gettext('Please complete the highlighted fields before posting.');
            feedback.classList.add('is-error');
            invalidFields[0].focus();
            return;
        }

        // This is only a progress message; success is shown after Django saves and redirects.
        feedback.textContent = gettext('Submitting your discussion.');
        feedback.classList.add('is-pending');
    });
}

// Keep the farming tips control in sync with the visible list and accessibility state.
function initializeTipsToggle() {
    const button = document.querySelector('#toggle-tips');
    const tips = document.querySelector('#tip-list');
    if (!button || !tips) return;

    button.hidden = false;
    button.addEventListener('click', () => {
        const willShowTips = tips.hidden;
        tips.hidden = !willShowTips;
        button.setAttribute('aria-expanded', String(willShowTips));
        button.textContent = willShowTips ? gettext('Hide farming tips') : gettext('Show farming tips');
    });
}

// Let farmers choose a phone photo or a saved image, preview it, and remove it easily.
function initializeProductImageUpload() {
    const input = document.querySelector('#id_image');
    if (!input) return;

    const takePhotoButton = document.querySelector('#take-product-photo');
    const choosePhotoButton = document.querySelector('#choose-product-photo');
    const removeSelectedButton = document.querySelector('#remove-selected-photo');
    const currentImage = document.querySelector('#current-product-image');
    const selectedImage = document.querySelector('#selected-product-image');
    const placeholder = document.querySelector('#photo-placeholder');
    const status = document.querySelector('#photo-status');
    const removeCurrentCheckbox = document.querySelector('#id_remove_image');
    let previewUrl = '';

    function showPlaceholder() {
        if (currentImage) currentImage.hidden = true;
        if (selectedImage) selectedImage.hidden = true;
        if (placeholder) placeholder.hidden = false;
    }

    function showSavedImage() {
        if (removeCurrentCheckbox && removeCurrentCheckbox.checked) {
            showPlaceholder();
        } else if (currentImage && currentImage.getAttribute('src')) {
            currentImage.hidden = false;
            if (selectedImage) selectedImage.hidden = true;
            if (placeholder) placeholder.hidden = true;
        } else {
            showPlaceholder();
        }
    }

    function clearSelectedPhoto(message) {
        input.value = '';
        if (previewUrl) {
            URL.revokeObjectURL(previewUrl);
            previewUrl = '';
        }
        if (selectedImage) selectedImage.removeAttribute('src');
        if (removeSelectedButton) removeSelectedButton.hidden = true;
        showSavedImage();
        status.textContent = message || gettext('Photo removed. You can choose another or continue without a photo.');
    }

    takePhotoButton.addEventListener('click', () => {
        input.value = '';
        input.setAttribute('capture', 'environment');
        input.click();
    });

    choosePhotoButton.addEventListener('click', () => {
        input.value = '';
        input.removeAttribute('capture');
        input.click();
    });

    input.addEventListener('change', () => {
        const file = input.files[0];
        if (!file) return;

        if (file.size > 5 * 1024 * 1024) {
            clearSelectedPhoto(gettext('That photo is too large. Choose one smaller than 5 MB.'));
            return;
        }
        const allowedImageTypes = ['image/jpeg', 'image/png', 'image/webp'];
        if (file.type && !allowedImageTypes.includes(file.type)) {
            clearSelectedPhoto(gettext('Choose a JPG, PNG, or WebP photo.'));
            return;
        }

        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = URL.createObjectURL(file);
        selectedImage.src = previewUrl;
        selectedImage.hidden = false;
        if (currentImage) currentImage.hidden = true;
        if (placeholder) placeholder.hidden = true;
        if (removeSelectedButton) removeSelectedButton.hidden = false;
        if (removeCurrentCheckbox) removeCurrentCheckbox.checked = false;
        status.textContent = gettext('Photo ready. It will be saved when you save this product.');
    });

    selectedImage.addEventListener('error', () => {
        clearSelectedPhoto(gettext('We could not preview that photo. Choose another photo or continue without one.'));
    });

    removeSelectedButton.addEventListener('click', () => clearSelectedPhoto());

    if (removeCurrentCheckbox) {
        removeCurrentCheckbox.addEventListener('change', () => {
            showSavedImage();
            status.textContent = removeCurrentCheckbox.checked
                ? gettext('The current photo will be removed when you save.')
                : gettext('The current photo will stay unless you choose a new one.');
        });
        if (removeCurrentCheckbox.checked) showPlaceholder();
    }
}

// Give clear feedback when adding, replacing, or removing the optional PDF.
function initializeProductPdfUpload() {
    const input = document.querySelector('#id_document');
    const status = document.querySelector('#pdf-upload-status');
    const currentDocument = document.querySelector('#current-product-document');
    const removeDocumentCheckbox = document.querySelector('#id_remove_document');
    if (!input || !status) return;

    function showDefaultMessage() {
        if (removeDocumentCheckbox && removeDocumentCheckbox.checked) {
            status.textContent = gettext('The current PDF will be removed when you save.');
        } else if (currentDocument) {
            status.textContent = gettext('Your current PDF will stay. Choose a PDF to replace it, or mark it for removal.');
        } else {
            status.textContent = gettext('No PDF is needed to save this product. You can leave this optional field empty.');
        }
    }

    input.addEventListener('change', () => {
        const file = input.files[0];
        if (!file) {
            showDefaultMessage();
            return;
        }
        const isPdf = file.type === 'application/pdf' || file.name.toLowerCase().endsWith('.pdf');
        if (!isPdf) {
            input.value = '';
            status.textContent = gettext('That does not look like a PDF. Choose a PDF file, or leave this optional field empty.');
            return;
        }
        if (file.size > 10 * 1024 * 1024) {
            input.value = '';
            status.textContent = gettext('That document is too large. Choose a PDF smaller than 10 MB.');
            return;
        }
        if (removeDocumentCheckbox) removeDocumentCheckbox.checked = false;
        status.textContent = currentDocument
            ? interpolate(gettext('PDF ready: %(name)s. It will replace the current PDF when you save.'), {name: file.name}, true)
            : interpolate(gettext('PDF ready: %(name)s. It will be added when you save.'), {name: file.name}, true);
    });

    if (removeDocumentCheckbox) {
        removeDocumentCheckbox.addEventListener('change', () => {
            if (removeDocumentCheckbox.checked) {
                input.value = '';
            }
            showDefaultMessage();
        });
        if (removeDocumentCheckbox.checked) showDefaultMessage();
    }
}
