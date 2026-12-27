#pragma once

#include <memory>

namespace juce {
class AudioFormatReader;
class InputStream;
}

namespace vcpi {
std::unique_ptr<juce::AudioFormatReader> openMp3(std::unique_ptr<juce::InputStream> source);
}
