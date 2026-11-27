// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title BasisOracle
/// @notice On-chain record of the Korea-versus-HSK price basis that the agent measured.
///
/// The agent in this repository is the first consumer of its own oracle, but the
/// point of publishing here is that any other agent on HSK Chain can read the same
/// numbers and verify that a decision was taken from data that existed at the time.
/// Each observation carries the publisher, the chain block it was measured at, and
/// the wall clock time, so a reader can reject anything stale or out of order.
///
/// Storage is a fixed ring per asset: the last 32 observations are kept and the
/// oldest is overwritten. Nothing is deleted, nothing grows without bound, and a
/// read never depends on an unbounded loop.
contract BasisOracle {
    /// @dev One measurement, all values scaled to integers.
    ///      Basis figures are in basis points, prices in their stated scale.
    struct Observation {
        int256 grossBps;      // Korean fair value against the DEX fill, before costs
        int256 netBps;        // after pool fee, impact, gas and the agent's margin
        uint256 krwPriceE0;   // Korean book price, whole KRW per unit
        uint256 fairUsdE8;    // Korean fair value in USD, 8 decimals
        uint256 dexExecUsdE8; // HSKSwap executable price in USD, 8 decimals
        uint64 observedAt;    // unix seconds, must increase per asset
        uint64 chainBlock;    // HSK Chain block the quote was read at
        address publisher;    // account that published
    }

    uint16 public constant HISTORY = 32;
    int256 public constant MAX_BPS = 100_000; // 1000 percent, a bound against junk input

    struct Ring {
        Observation[HISTORY] rows;
        uint16 cursor; // next slot to write
        uint16 count;  // how many slots are filled
    }

    address public owner;
    bool public paused;
    mapping(address => bool) public publishers;
    mapping(bytes32 => Ring) private _rings;
    mapping(bytes32 => uint256) public publishCount;

    event Published(bytes32 indexed assetId, int256 grossBps, int256 netBps, uint64 observedAt,
                    address indexed publisher);
    event PublisherSet(address indexed publisher, bool allowed);
    event PausedSet(bool paused);
    event OwnershipTransferred(address indexed from, address indexed to);

    error NotOwner();
    error NotPublisher();
    error IsPaused();
    error EmptyAsset();
    error StaleObservation(uint64 provided, uint64 latest);
    error OutOfRangeBps(int256 value);
    error NoObservation();

    modifier onlyOwner() {
        if (msg.sender != owner) revert NotOwner();
        _;
    }

    constructor() {
        owner = msg.sender;
        publishers[msg.sender] = true;
        emit PublisherSet(msg.sender, true);
        emit OwnershipTransferred(address(0), msg.sender);
    }

    // ------------------------------------------------------------------ admin

    function setPublisher(address account, bool allowed) external onlyOwner {
        publishers[account] = allowed;
        emit PublisherSet(account, allowed);
    }

    function setPaused(bool value) external onlyOwner {
        paused = value;
        emit PausedSet(value);
    }

    function transferOwnership(address next) external onlyOwner {
        if (next == address(0)) revert NotOwner();
        emit OwnershipTransferred(owner, next);
        owner = next;
    }

    // ---------------------------------------------------------------- publish

    /// @notice Record one measurement for an asset.
    /// @dev Rejects a timestamp that is not strictly newer than the stored one, so a
    ///      replay or a clock going backwards cannot overwrite a valid observation.
    function publish(
        bytes32 assetId,
        int256 grossBps,
        int256 netBps,
        uint256 krwPriceE0,
        uint256 fairUsdE8,
        uint256 dexExecUsdE8,
        uint64 observedAt,
        uint64 chainBlock
    ) external {
        if (paused) revert IsPaused();
        if (!publishers[msg.sender]) revert NotPublisher();
        if (assetId == bytes32(0)) revert EmptyAsset();
        if (_outOfRange(grossBps) || _outOfRange(netBps)) revert OutOfRangeBps(
            _outOfRange(grossBps) ? grossBps : netBps
        );

        Ring storage ring = _rings[assetId];
        if (ring.count > 0) {
            Observation storage last = ring.rows[(ring.cursor + HISTORY - 1) % HISTORY];
            if (observedAt <= last.observedAt) revert StaleObservation(observedAt, last.observedAt);
        }

        ring.rows[ring.cursor] = Observation({
            grossBps: grossBps,
            netBps: netBps,
            krwPriceE0: krwPriceE0,
            fairUsdE8: fairUsdE8,
            dexExecUsdE8: dexExecUsdE8,
            observedAt: observedAt,
            chainBlock: chainBlock,
            publisher: msg.sender
        });
        ring.cursor = uint16((ring.cursor + 1) % HISTORY);
        if (ring.count < HISTORY) ring.count += 1;
        publishCount[assetId] += 1;

        emit Published(assetId, grossBps, netBps, observedAt, msg.sender);
    }

    // ------------------------------------------------------------------- read

    /// @notice Most recent observation for an asset.
    function latest(bytes32 assetId) external view returns (Observation memory) {
        Ring storage ring = _rings[assetId];
        if (ring.count == 0) revert NoObservation();
        return ring.rows[(ring.cursor + HISTORY - 1) % HISTORY];
    }

    /// @notice Walk back through history: back = 0 is the latest, 1 the one before.
    function at(bytes32 assetId, uint256 back) external view returns (Observation memory) {
        Ring storage ring = _rings[assetId];
        if (back >= ring.count) revert NoObservation();
        uint256 index = (uint256(ring.cursor) + HISTORY - 1 - back) % HISTORY;
        return ring.rows[index];
    }

    /// @notice Oldest to newest, at most HISTORY entries.
    function history(bytes32 assetId) external view returns (Observation[] memory rows) {
        Ring storage ring = _rings[assetId];
        rows = new Observation[](ring.count);
        uint256 start = (uint256(ring.cursor) + HISTORY - ring.count) % HISTORY;
        for (uint256 i = 0; i < ring.count; i++) {
            rows[i] = ring.rows[(start + i) % HISTORY];
        }
    }

    /// @notice Whether the latest observation for an asset is younger than maxAge seconds.
    function isFresh(bytes32 assetId, uint64 maxAge) external view returns (bool) {
        Ring storage ring = _rings[assetId];
        if (ring.count == 0) return false;
        Observation storage last = ring.rows[(ring.cursor + HISTORY - 1) % HISTORY];
        return last.observedAt + maxAge >= uint64(block.timestamp);
    }

    function observationCount(bytes32 assetId) external view returns (uint256) {
        return _rings[assetId].count;
    }

    function _outOfRange(int256 value) private pure returns (bool) {
        return value > MAX_BPS || value < -MAX_BPS;
    }
}
