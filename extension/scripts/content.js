function renderRandomizeButton() {
// ytmusic-search-box
    document.getElementById('randomize-button')?.remove();
    const searchBox = document.getElementsByClassName('search-box');
    if (!searchBox) {
        console.log('Search box not found');
        return;
    }

    // add svg from resources/RandomizeButton.svg
    const randomsSvg = document.createElement('img');
    // chrome and firefox compatibility
    randomsSvg.src = typeof chrome !== 'undefined' ? chrome.runtime.getURL('resources/RandomizeButton.svg') : browser.runtime.getURL('resources/RandomizeButton.svg');
    randomsSvg.alt = 'Randomize';
    randomsSvg.style.width = '24px';
    randomsSvg.style.height = '24px';

    // create button
    const randomizeButton = document.createElement('button');
    randomizeButton.id = 'randomize-button';
    randomizeButton.style.backgroundColor = 'transparent';
    randomizeButton.style.border = 'none';
    randomizeButton.style.cursor = 'pointer';
    randomizeButton.style.padding = '0';
    randomizeButton.style.marginRight = '5px';
    randomizeButton.appendChild(randomsSvg);

    // add click event listener to button
    randomizeButton.addEventListener('click', () => {
        console.log('Randomize button clicked');
        chrome.runtime.sendMessage({ action: 'randomize' });
    });

    // append button to search box
    searchBox.item(0).appendChild(randomizeButton);
}

renderRandomizeButton();